// v0.37 One icon set for the whole app. Before it, the sidebar used 18 hand-drawn icons in two
// stroke widths, and buttons used text glyphs (◉ ☰ ↻ ⌂ ■ ↖ ↶ …). Those glyphs render differently
// on every OS and font and do not line up with the text.
// Rules (Apple SF Symbols / HIG-style line icons):
//   - 24×24 grid with a 2 px safe area;
//   - one stroke weight (1.75), rounded caps and joins, corner radius 2, no fills;
//   - icons sit on the text baseline and take currentColor, so they follow the theme and the
//     disabled state.
// Markup: <svg data-icon="name"></svg>. This script draws the shapes with createElementNS
// (no innerHTML, CSP-safe). Other scripts call window.icon(name) for icons they create.
(() => {
"use strict";
// p: path · c: circle cx cy r · r: rect x y w h rx
const I={
 home:["p:M3.5 10.5 12 3.5l8.5 7","p:M5.5 9v10.5a1 1 0 0 0 1 1H10v-6h4v6h3.5a1 1 0 0 0 1-1V9"],
 map:["p:M9 4.5 3.6 6.6a1 1 0 0 0-.6.9v11.8a.5.5 0 0 0 .7.5L9 17.7l6 2 5.4-2.1a1 1 0 0 0 .6-.9V4.9a.5.5 0 0 0-.7-.5L15 6.5z","p:M9 4.5v13.2","p:M15 6.5v13.2"],
 control:["r:3 7 18 11 5.5","p:M7.5 10.5v4","p:M5.5 12.5h4","c:15.5 11.5 .6","c:17.5 13.8 .6"],
 dock:["p:M6 20.5V5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v15.5","p:M3.5 20.5h17","c:12 9 2.5","p:M9.5 15h5"],
 missions:["p:M5 21V4","p:M5 4.5h10.5l-1.8 3.75 1.8 3.75H5"],
 composer:["p:m12 3.5 8.5 4.5-8.5 4.5L3.5 8z","p:m3.5 12 8.5 4.5 8.5-4.5","p:m3.5 16 8.5 4.5 8.5-4.5"],
 studio:["p:m12 3.5 2.6 5.3 5.9.9-4.25 4.1 1 5.8L12 16.9l-5.25 2.7 1-5.8L3.5 9.7l5.9-.9z"],
 automation:["r:3.5 3.5 7 7 2","r:13.5 13.5 7 7 2","p:M7 10.5v3a3 3 0 0 0 3 3h3.5"],
 schedule:["r:3.5 5 17 15.5 2","p:M8 3v4","p:M16 3v4","p:M3.5 10h17","p:M8 14h.01","p:M12 14h.01","p:M16 14h.01","p:M8 17h.01","p:M12 17h.01"],
 mapstudio:["p:M11 4H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-5","p:M17.8 3.7a1.9 1.9 0 0 1 2.7 2.7L13 13.9l-3.5.9.9-3.5z"],
 analytics:["p:M3.5 3.5v15a2 2 0 0 0 2 2h15","p:M8.5 16.5v-4","p:M13 16.5V8","p:M17.5 16.5v-6"],
 history:["p:M3.5 12a8.5 8.5 0 1 0 2.5-6","p:M3.5 4v4.5H8","p:M12 7.5V12l3 1.8"],
 maintenance:["p:M14.5 6.5a4.5 4.5 0 0 0 5.6 5.6 4.5 4.5 0 0 1-6 3.4l-6 6a2.1 2.1 0 0 1-3-3l6-6a4.5 4.5 0 0 1 3.4-6z"],
 diagnostics:["p:M3 12h4l2.5-6 5 12 2.5-6h4"],
 settings:["p:M4 7h9","p:M17 7h3","c:15 7 2","p:M4 17h3","p:M11 17h9","c:9 17 2"],
 phone:["r:7 2.5 10 19 2.5","p:M11 18.5h2"],
 menu:["p:M4 7h16","p:M4 12h16","p:M4 17h16"],
 refresh:["p:M20 12a8 8 0 1 1-2.4-5.7","p:M20 4v4.5h-4.5"],
 stop:["r:6 6 12 12 2"],
 play:["p:M8 5.5v13l10.5-6.5z"],
 pause:["p:M9 5.5v13","p:M15 5.5v13"],
 up:["p:M12 19V5","p:m6 11 6-6 6 6"],
 down:["p:M12 5v14","p:m6 13 6 6 6-6"],
 left:["p:M19 12H5","p:m11 6-6 6 6 6"],
 right:["p:M5 12h14","p:m13 6 6 6-6 6"],
 up_left:["p:M17 17 7 7","p:M7 15V7h8"],
 up_right:["p:M7 17 17 7","p:M9 7h8v8"],
 down_left:["p:M17 7 7 17","p:M7 9v8h8"],
 down_right:["p:M7 7l10 10","p:M17 9v8H9"],
 spin_left:["p:M4.5 12a7.5 7.5 0 1 0 2.2-5.3","p:M4.5 3.5v4.5H9"],
 spin_right:["p:M19.5 12a7.5 7.5 0 1 1-2.2-5.3","p:M19.5 3.5v4.5H15"],
 undo:["p:M9 14 4 9l5-5","p:M4 9h10.5a5.5 5.5 0 0 1 0 11H11"],
 redo:["p:m15 14 5-5-5-5","p:M20 9H9.5a5.5 5.5 0 0 0 0 11H13"],
 robot:["c:12 12 8.5","p:M7.2 8.6a6 6 0 0 1 9.6 0","c:12 12 2"],
 scan:["p:M4 8V6a2 2 0 0 1 2-2h2","p:M16 4h2a2 2 0 0 1 2 2v2","p:M20 16v2a2 2 0 0 1-2 2h-2","p:M8 20H6a2 2 0 0 1-2-2v-2","p:M7.5 12h9"],
 sparkle:["p:M12 3.5l1.9 5.1 5.1 1.9-5.1 1.9L12 17.5l-1.9-5.1L5 10.5l5.1-1.9z","p:M19 17v4","p:M17 19h4"],
 droplet:["p:M12 3.5s6 6.4 6 10.5a6 6 0 0 1-12 0c0-4.1 6-10.5 6-10.5z"],
 wind:["p:M3.5 9h11a2.5 2.5 0 1 0-2.5-2.5","p:M3.5 15h14.5a2.5 2.5 0 1 1-2.5 2.5","p:M3.5 12h7"],
 edge:["r:3.5 3.5 17 17 2","r:7.5 7.5 9 9 1","p:M3.5 7.5h4"],
 quiet:["p:M11 5 6.5 8.5H3.5v7h3L11 19z","p:m16 9.5 5 5","p:m21 9.5-5 5"],
 check:["p:m4.5 12.5 5 5 10-11"],
 route:["c:6 18 2","c:18 6 2","p:M8 18h7.5a3.5 3.5 0 0 0 0-7h-7a3.5 3.5 0 0 1 0-7H16"],
 layers_plus:["p:m12 3.5 8.5 4.5-8.5 4.5L3.5 8z","p:m3.5 12 8.5 4.5 3-1.6","p:M19 14.5v6","p:M16 17.5h6"],
 search:["c:11 11 6.5","p:m20.5 20.5-4.8-4.8"],
 sound:["p:M4 9.5v5h3.5L12 18.5v-13L7.5 9.5z","p:M15.5 9a4.2 4.2 0 0 1 0 6","p:M18.2 6.3a8 8 0 0 1 0 11.4"],
 bell:["p:M6 16.5V11a6 6 0 0 1 12 0v5.5l1.5 2h-15z","p:M10 20.5h4"],
 alert:["p:M12 4 2.8 19.5a1 1 0 0 0 .9 1.5h16.6a1 1 0 0 0 .9-1.5z","p:M12 10v4.5","p:M12 17.5h.01"],
 hand:["p:M8 13V5.5a1.5 1.5 0 0 1 3 0V11","p:M11 10.5V4a1.5 1.5 0 0 1 3 0v6.5","p:M14 10.5V5.5a1.5 1.5 0 0 1 3 0V14a7 7 0 0 1-7 7h-.5a6 6 0 0 1-4.7-2.3L3.5 15.6a1.5 1.5 0 0 1 2.3-1.9L8 16"],
 chevron:["p:m9 6 6 6-6 6"],
 plus:["p:M12 5v14","p:M5 12h14"],
 power:["p:M12 3.5v8","p:M6.4 6.6a8 8 0 1 0 11.2 0"],
 minus:["p:M5 12h14"],
 expand:["p:M4 9V4h5","p:M20 9V4h-5","p:M4 15v5h5","p:M20 15v5h-5"],
 fit:["r:4 4 16 16 2","p:M9 9h6v6H9z"],
 help:["c:12 12 8.5","p:M9.6 9.3a2.5 2.5 0 0 1 4.8.9c0 1.7-2.4 2.2-2.4 3.6","p:M12 17h.01"],
 pointer:["p:M5 4l5.5 15 2.2-6.3L19 10.5z"],
 polygon:["p:M5 8.5 12 4l7 4.5-2 9H7z","c:5 8.5 .9","c:12 4 .9","c:19 8.5 .9","c:17 17.5 .9","c:7 17.5 .9"],
 square:["r:4.5 4.5 15 15 2"],
 line:["p:M5 19 19 5","c:5 19 1.2","c:19 5 1.2"],
 ruler:["p:M3.5 15.5 15.5 3.5l5 5-12 12z","p:M7 12l2 2","p:M10 9l1.5 1.5","p:M13 6l2 2"],
 scissors:["c:6 6 2.5","c:6 18 2.5","p:M8 7.5 20 18","p:M8 16.5 20 6"],
};
const NS="http://www.w3.org/2000/svg";
function draw(svg,name){
 const spec=I[name];if(!spec)return svg;
 svg.setAttribute("viewBox","0 0 24 24");svg.setAttribute("fill","none");svg.setAttribute("stroke","currentColor");
 svg.setAttribute("stroke-width","1.75");svg.setAttribute("stroke-linecap","round");svg.setAttribute("stroke-linejoin","round");
 svg.setAttribute("aria-hidden","true");svg.setAttribute("focusable","false");
 svg.replaceChildren(...spec.map(s=>{
  const [t,v]=[s[0],s.slice(2)];
  if(t==="p"){const n=document.createElementNS(NS,"path");n.setAttribute("d",v);return n}
  const a=v.split(" ").map(Number);
  if(t==="c"){const n=document.createElementNS(NS,"circle");n.setAttribute("cx",a[0]);n.setAttribute("cy",a[1]);n.setAttribute("r",a[2]);return n}
  const n=document.createElementNS(NS,"rect");n.setAttribute("x",a[0]);n.setAttribute("y",a[1]);n.setAttribute("width",a[2]);n.setAttribute("height",a[3]);n.setAttribute("rx",a[4]||0);return n;
 }));
 svg.dataset.icon=name;return svg;
}
window.ICON_NAMES=Object.keys(I);
window.icon=(name,cls="i")=>{const s=draw(document.createElementNS(NS,"svg"),name);s.setAttribute("class",cls);return s};
window.drawIcons=(root=document)=>root.querySelectorAll("svg[data-icon]").forEach(s=>{if(!s.firstChild)draw(s,s.dataset.icon)});
window.drawIcons();
document.addEventListener("DOMContentLoaded",()=>window.drawIcons());
})();
