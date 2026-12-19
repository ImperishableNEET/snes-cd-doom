'use strict';
const $ = id => document.getElementById(id);
const canvas = document.querySelector('canvas');
const context = canvas.getContext('2d');
let image, output;
const held = new Set();
const speaker=typeof makePlayerAudio==='function'?makePlayerAudio():null;
const buttons = new Map([['KeyX',0],['KeyZ',1],['Enter',3],['ArrowUp',4],['ArrowDown',5],
 ['ArrowLeft',6],['ArrowRight',7],['KeyC',8],['KeyV',9],['KeyA',10],['KeyD',11]]);
const stateAt = 0x400;
let deck, paused = false, fault = '', retry = 0, last = 0, lag = 0, loadVersion = 0;
const read = index => deck.dv.getUint32(stateAt + index*4,true);
function paint(){
 if(deck?.flips){
  if(!image||image.width!==deck.width){
   canvas.width=deck.width;
   canvas.height=H;
   image=context.createImageData(deck.width,H);
   output=new Uint32Array(image.data.buffer);
  }
  deck.scan(output);
  context.putImageData(image,0,0);
 }
 const phase=deck?read(0):0;
 let status=fault || (paused?'Paused':'');
 if(!status){
  if(phase===4)status=discs.length===1?'Level complete. Press Enter to retry.':'Relay secured. Press Enter to retry from memory.';
  else if(phase===255)status=new TextDecoder().decode(deck.mem.subarray(0x468,0x508)).split('\0')[0];
  else if(deck?.residentBoot&&deck.bootReadyFrame===null)status='Loading accelerator program from CD…';
  else if(phase===1)status='Reading level pack from CDâ€¦';
  else if(phase===2 || phase===3&&!deck.flips)status='Preparing levelâ€¦';
  else if(!deck)status='Starting the SNES-CDâ€¦';
 }
 $('retry').disabled=phase!==3&&phase!==4;
 $('message').textContent=status;
 $('message').hidden=!status;
 $('pause').textContent=paused?'Resume':'Pause';
 if(deck){
  const lba=deck.head;
  $('meter').textContent='R3000 Â· 21.477 MHz\nData LBA '+lba+'  /  Reads '+read(5)
   +'\nPicture '+read(6)+'  /  Game tic '+read(8)
   +(read(4)?'\nCD transfer '+(read(4)-read(3))+' frames':'');
 }
}
async function boot(){
 const version=++loadVersion;
 deck=null;fault='';paused=false;lag=0;retry=0;held.clear();
 speaker?.stopAll();
 context.clearRect(0,0,canvas.width,canvas.height);
 paint();
 try {
  const encoded=discs[$('disc').selectedIndex];
  const raw=Uint8Array.fromBase64?Uint8Array.fromBase64(encoded):Uint8Array.from(atob(encoded),char=>char.charCodeAt(0));
  const candidate=await mountPts2(raw,speaker?.sound??(()=>{}));
  if(version===loadVersion)deck=candidate;
 } catch (e) {if(version===loadVersion)fault=e.message;}
 paint();
}
function tick(){
 let pad=0;
 for(const code of held)pad|=1<<buttons.get(code);
 if(retry>0){retry--;pad|=8;}
 deck.tick([pad,0,0,0]);
}
function frame(now){
 lag+=last?Math.min(now-last,66):0;
 last=now;
 while(lag>=1000/60){
  if(deck&&!paused&&!fault){
   try{tick()}catch(e){fault=e.message;}
  }
  lag-=1000/60;
 }
 paint();
 requestAnimationFrame(frame);
}
window.addEventListener('keydown',e=>{
 if(e.target.tagName==='SELECT'||e.target.tagName==='BUTTON'&&e.code==='Enter'||e.ctrlKey||e.altKey||e.metaKey)return;
 if(e.code==='Space'){e.preventDefault();if(!e.repeat)togglePause();return;}
 if(buttons.has(e.code)){
  e.preventDefault();held.add(e.code);
  if(!paused&&!e.repeat)speaker?.unlock();
 }
});
function togglePause(){
 paused=!paused;
 if(paused)speaker?.pause();
 else speaker?.unlock();
}
window.addEventListener('keyup',e=>held.delete(e.code));
window.addEventListener('blur',()=>held.clear());
document.addEventListener('visibilitychange',()=>{if(document.hidden){paused=true;speaker?.pause();held.clear();}});
$('retry').onclick=()=>{retry=12;paused=false;speaker?.unlock();};
$('sound')?.addEventListener('click',async ()=>{
 try {
  await speaker.unlock();
  if(paused)speaker.pause();
  $('sound').hidden=true;
 } catch(e) {fault=e.message;}
});
$('expand').onclick=()=>canvas.requestFullscreen();
$('pause').onclick=togglePause;
$('boot').onclick=boot;
$('disc').onchange=boot;
boot();
requestAnimationFrame(frame);
