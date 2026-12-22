"""A small QR code encoder (byte mode, error correction level M, versions 1-10) for the address
shown in «Другие устройства»: a phone camera opens Vacuum without typing it. No dependency.

Follows ISO/IEC 18004 the way Project Nayuki's reference implementation does; the tests compare
the matrices with the segno library for every mask, so a mistake here cannot go unnoticed."""

ECC_PER_BLOCK=(None,10,16,26,18,24,16,18,22,22,26)   # level M, versions 1-10
BLOCKS=(None,1,1,1,2,2,4,4,4,5,5)
FORMAT_M=0                                            # level M in the format bits

def _gf_mul(x,y):
    z=0
    for i in reversed(range(8)):
        z=(z<<1)^((z>>7)*0x11D)
        z^=((y>>i)&1)*x
    return z

def _rs_divisor(degree):
    result=[0]*(degree-1)+[1]; root=1
    for _ in range(degree):
        for j in range(degree):
            result[j]=_gf_mul(result[j],root)
            if j+1<degree: result[j]^=result[j+1]
        root=_gf_mul(root,2)
    return result

def _rs_remainder(data,divisor):
    result=[0]*len(divisor)
    for b in data:
        factor=b^result.pop(0); result.append(0)
        for i,coef in enumerate(divisor): result[i]^=_gf_mul(coef,factor)
    return result

def _raw_modules(ver):
    result=(16*ver+128)*ver+64
    if ver>=2:
        n=ver//7+2; result-=(25*n-10)*n-55
        if ver>=7: result-=36
    return result

def _data_codewords(ver): return _raw_modules(ver)//8-ECC_PER_BLOCK[ver]*BLOCKS[ver]

def _alignment(ver):
    if ver==1: return []
    n=ver//7+2; size=ver*4+17
    step=(ver*4+n*2+1)//(n*2-2)*2
    return [6]+sorted(size-7-i*step for i in range(n-1))

MASKS=(lambda x,y:(x+y)%2==0, lambda x,y:y%2==0, lambda x,y:x%3==0, lambda x,y:(x+y)%3==0,
       lambda x,y:(x//3+y//2)%2==0, lambda x,y:x*y%2+x*y%3==0, lambda x,y:(x*y%2+x*y%3)%2==0,
       lambda x,y:((x+y)%2+x*y%3)%2==0)

class _Grid:
    def __init__(self,ver):
        self.ver=ver; self.size=ver*4+17
        self.m=[[False]*self.size for _ in range(self.size)]; self.f=[[False]*self.size for _ in range(self.size)]
    def set(self,x,y,dark): self.m[y][x]=dark; self.f[y][x]=True

    def functions(self):
        s=self.size
        for i in range(s): self.set(6,i,i%2==0); self.set(i,6,i%2==0)
        for cx,cy in ((3,3),(s-4,3),(3,s-4)):
            for dy in range(-4,5):
                for dx in range(-4,5):
                    x,y=cx+dx,cy+dy
                    if 0<=x<s and 0<=y<s: self.set(x,y,max(abs(dx),abs(dy)) not in (2,4))
        pos=_alignment(self.ver); last=len(pos)-1
        for i,ax in enumerate(pos):
            for j,ay in enumerate(pos):
                if (i,j) in ((0,0),(0,last),(last,0)): continue
                for dy in range(-2,3):
                    for dx in range(-2,3): self.set(ax+dx,ay+dy,max(abs(dx),abs(dy))!=1)
        self.format(0)
        if self.ver>=7:
            rem=self.ver
            for _ in range(12): rem=(rem<<1)^((rem>>11)*0x1F25)
            bits=self.ver<<12|rem
            for i in range(18):
                dark=(bits>>i)&1==1; a=s-11+i%3; b=i//3
                self.set(a,b,dark); self.set(b,a,dark)

    def format(self,mask):
        data=FORMAT_M<<3|mask; rem=data
        for _ in range(10): rem=(rem<<1)^((rem>>9)*0x537)
        bits=(data<<10|rem)^0x5412; s=self.size
        bit=lambda i:(bits>>i)&1==1
        for i in range(6): self.set(8,i,bit(i))
        self.set(8,7,bit(6)); self.set(8,8,bit(7)); self.set(7,8,bit(8))
        for i in range(9,15): self.set(14-i,8,bit(i))
        for i in range(8): self.set(s-1-i,8,bit(i))
        for i in range(8,15): self.set(8,s-15+i,bit(i))
        self.set(8,s-8,True)

    def codewords(self,data):
        i=0; s=self.size; right=s-1
        while right>=1:
            if right==6: right=5
            for vert in range(s):
                for j in range(2):
                    x=right-j; up=((right+1)&2)==0; y=s-1-vert if up else vert
                    if not self.f[y][x] and i<len(data)*8:
                        self.m[y][x]=(data[i>>3]>>(7-(i&7)))&1==1; i+=1
            right-=2

    def apply(self,mask):
        fn=MASKS[mask]
        for y in range(self.size):
            for x in range(self.size):
                if not self.f[y][x] and fn(x,y): self.m[y][x]=not self.m[y][x]

def _penalty(m):
    """ISO 18004 mask penalty (rules 1-4), close enough to pick a well-scannable mask."""
    s=len(m); total=0
    for lines in (m,[list(c) for c in zip(*m)]):
        for row in lines:
            run=1
            for i in range(1,s+1):
                if i<s and row[i]==row[i-1]: run+=1; continue
                if run>=5: total+=run-2
                run=1
            bits="".join("1" if v else "0" for v in row)
            for pat in ("10111010000","00001011101"): total+=40*bits.count(pat)
    for y in range(s-1):
        for x in range(s-1):
            if m[y][x]==m[y][x+1]==m[y+1][x]==m[y+1][x+1]: total+=3
    dark=sum(v for row in m for v in row)
    total+=abs(dark*20-s*s*10)//(s*s)*10
    return total

def encode(text,mask=None,version=None):
    """The QR matrix (list of rows of bools, no quiet zone) for text."""
    data=text.encode("utf-8")
    for ver in ([version] if version else range(1,11)):
        count_bits=8 if ver<10 else 16
        if 4+count_bits+8*len(data)<=_data_codewords(ver)*8: break
    else: raise ValueError("Text too long for a QR code")
    bits=[]
    def put(value,n): bits.extend((value>>i)&1 for i in reversed(range(n)))
    put(4,4); put(len(data),count_bits)
    for b in data: put(b,8)
    cap=_data_codewords(ver)*8
    bits.extend([0]*min(4,cap-len(bits)))
    bits.extend([0]*(-len(bits)%8))
    pad=0xEC
    while len(bits)<cap: put(pad,8); pad^=0xEC^0x11
    words=[int("".join(map(str,bits[i:i+8])),2) for i in range(0,len(bits),8)]
    # Error correction blocks, interleaved
    n=BLOCKS[ver]; ecl=ECC_PER_BLOCK[ver]; raw=_raw_modules(ver)//8
    short=n-raw%n; short_len=raw//n; div=_rs_divisor(ecl); blocks=[]; k=0
    for i in range(n):
        d=words[k:k+short_len-ecl+(0 if i<short else 1)]; k+=len(d)
        ecc=_rs_remainder(d,div)
        if i<short: d=d+[0]
        blocks.append(d+ecc)
    out=[]
    for i in range(len(blocks[0])):
        for j,b in enumerate(blocks):
            if i!=short_len-ecl or j>=short: out.append(b[i])
    best=None
    for mk in ([mask] if mask is not None else range(8)):
        g=_Grid(ver); g.functions(); g.codewords(out); g.apply(mk); g.format(mk)
        score=_penalty(g.m) if mask is None else 0
        if best is None or score<best[0]: best=(score,g.m)
    return best[1]

def svg_path(matrix,border=4):
    """An SVG path (d attribute) for the dark modules, in a viewBox of size+2*border."""
    parts=[]
    for y,row in enumerate(matrix):
        x=0
        while x<len(row):
            if row[x]:
                start=x
                while x<len(row) and row[x]: x+=1
                parts.append(f"M{start+border},{y+border}h{x-start}v1h-{x-start}z")
            else: x+=1
    return "".join(parts)
