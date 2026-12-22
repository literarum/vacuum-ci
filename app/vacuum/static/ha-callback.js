/* Home Assistant sign-in finished: tell the Vacuum window and close this one. */
"use strict";
try{if(window.opener&&!window.opener.closed){window.opener.postMessage({type:"vacuum-ha-login"},location.origin);setTimeout(()=>window.close(),1200)}}catch{}
