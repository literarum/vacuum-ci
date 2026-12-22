"use strict";
// Orthographic view. Depth increases toward the camera. Use a stencil mask
// for concave faces so the triangle fan never fills holes outside a room.
window.drawDepth=(()=>{
 let gl,program,buffer,position,color;
 function shader(type,source){
   const s=gl.createShader(type);
   gl.shaderSource(s,source);gl.compileShader(s);
   if(!gl.getShaderParameter(s,gl.COMPILE_STATUS)){gl.deleteShader(s);return null}
   return s;
 }
 function init(canvas){
   gl=canvas.getContext("webgl",{antialias:true,depth:true,stencil:true,preserveDrawingBuffer:true});
   if(!gl||!gl.getContextAttributes()?.stencil)return false;
   const vertex=shader(gl.VERTEX_SHADER,"attribute vec3 p;void main(){gl_Position=vec4(p,1.0);}");
   const pixel=shader(gl.FRAGMENT_SHADER,"precision mediump float;uniform vec3 tint;void main(){gl_FragColor=vec4(tint,1.0);}");
   if(!vertex||!pixel)return false;
   program=gl.createProgram();
   for(const s of [vertex,pixel]){gl.attachShader(program,s);gl.deleteShader(s)}
   gl.linkProgram(program);
   if(!gl.getProgramParameter(program,gl.LINK_STATUS)){program=null;return false}
   buffer=gl.createBuffer();position=gl.getAttribLocation(program,"p");color=gl.getUniformLocation(program,"tint");
   canvas.addEventListener("webglcontextrestored",()=>{program=null},{once:true});
   return true;
 }
 return (canvas,faces,az,el)=>{
   if(!program&&!init(canvas)||gl.isContextLost())return false;
   let left=Infinity,right=-Infinity,bottom=Infinity,top=-Infinity,near=-Infinity,far=Infinity;
   const vertices=[],ranges=[];
   for(const f of faces){
     const start=vertices.length/3;
     for(let i=0;i<f.vertices.length;i++){
       const [x,y,z]=f.vertices[i],[u,v]=f.points[i];
       const d=(x*Math.sin(az)+y*Math.cos(az))*Math.cos(el)+z*Math.sin(el);
       vertices.push(u,-v,-d);
       left=Math.min(left,u);right=Math.max(right,u);bottom=Math.min(bottom,-v);top=Math.max(top,-v);
       near=Math.max(near,d);far=Math.min(far,d);
     }
     const tint=f.cls==="sp3-floor"?[.58,.75,.91]:f.cls.includes("object")?[.91,.63,.35]:[.48,.56,.67];
     const shade=f.cls.includes("top")?1.20:f.cls==="sp3-floor"?1:.78+.17*Math.abs(Math.sin(az+start));
     ranges.push({start,n:f.vertices.length,tint:tint.map(v=>v*shade)});
   }
   const scale=1.85/Math.max(.01,(right-left)/canvas.width,(top-bottom)/canvas.height);
   for(let i=0;i<vertices.length;i+=3){
     vertices[i]=(vertices[i]-(left+right)/2)*scale/canvas.width;
     vertices[i+1]=(vertices[i+1]-(top+bottom)/2)*scale/canvas.height;
     vertices[i+2]=(vertices[i+2]+(near+far)/2)*1.9/Math.max(.01,near-far);
   }
   gl.viewport(0,0,canvas.width,canvas.height);
   gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT|gl.STENCIL_BUFFER_BIT);
   gl.useProgram(program);gl.bindBuffer(gl.ARRAY_BUFFER,buffer);
   gl.bufferData(gl.ARRAY_BUFFER,new Float32Array(vertices),gl.DYNAMIC_DRAW);
   gl.enableVertexAttribArray(position);gl.vertexAttribPointer(position,3,gl.FLOAT,false,0,0);
   gl.enable(gl.DEPTH_TEST);gl.depthFunc(gl.LEQUAL);
   for(const {start,n,tint} of ranges){
     if(n<3)continue;
     if(n>3){
       gl.enable(gl.STENCIL_TEST);gl.stencilFunc(gl.ALWAYS,0,1);gl.stencilOp(gl.KEEP,gl.INVERT,gl.INVERT);
       gl.colorMask(false,false,false,false);gl.depthMask(false);
       gl.drawArrays(gl.TRIANGLE_FAN,start,n);
       gl.colorMask(true,true,true,true);gl.depthMask(true);
       gl.stencilFunc(gl.EQUAL,1,1);gl.stencilOp(gl.KEEP,gl.ZERO,gl.ZERO);
     }
     gl.uniform3fv(color,tint);gl.drawArrays(gl.TRIANGLE_FAN,start,n);
     gl.disable(gl.STENCIL_TEST);
     gl.uniform3f(color,.22,.31,.44);gl.drawArrays(gl.LINE_LOOP,start,n);
   }
   return gl.getError()===gl.NO_ERROR;
 };
})();
