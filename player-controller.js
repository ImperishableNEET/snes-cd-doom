'use strict';

let switchN64Device, switchN64Actions;

function doom64Actions({a,b,z,start,l,r,cUp,cDown,cLeft,cRight,up,down,left,right}){
 return {
  forward:up,back:down,left:left&&!cDown,right:right&&!cDown,
  strafeLeft:l||(cDown&&left),strafeRight:r||(cDown&&right),
  fire:z,use:cRight,run:cLeft,automap:cUp,menu:start,cycle:b,previous:a,
 };
}

function decodeSwitchN64(reportId,data){
 // Nintendo's full input report has 24 button bits and packed 12-bit stick axes.
 if(reportId===0x30 && data.byteLength>=8){
  const face=data.getUint8(2), center=data.getUint8(3), dpad=data.getUint8(4);
  const x=(data.getUint8(5)|(data.getUint8(6)&15)<<8)-2048;
  const y=(data.getUint8(6)>>>4|data.getUint8(7)<<4)-2048;
  return doom64Actions({
   a:Boolean(face&8),b:Boolean(face&4),z:Boolean(dpad&128),
   start:Boolean(center&2),l:Boolean(dpad&64),r:Boolean(face&64),
   cUp:Boolean(face&1),cDown:Boolean(face&128),cLeft:Boolean(face&2),cRight:Boolean(center&1),
   up:y>716||Boolean(dpad&2),down:y< -716||Boolean(dpad&1),
   left:x< -716||Boolean(dpad&8),right:x>716||Boolean(dpad&4),
  });
 }
 if(reportId!==0x3f || data.byteLength<7)return null;
 const first=data.getUint8(0), second=data.getUint8(1), hat=data.getUint8(2)&15;
 const x=data.getUint16(3,true)-32768, y=data.getUint16(5,true)-32768;
 return doom64Actions({
  a:Boolean(first&2),b:Boolean(first&1),z:Boolean((first&64)||(second&4)),
  start:Boolean(second&2),l:Boolean(first&16),r:Boolean(first&32),
  cUp:Boolean(first&4),cDown:Boolean(first&128),cLeft:Boolean(first&8),cRight:Boolean(second&1),
  up:y< -11468||[0,1,7].includes(hat),down:y>11468||[3,4,5].includes(hat),
  left:x< -11468||[5,6,7].includes(hat),right:x>11468||[1,2,3].includes(hat),
 });
}

function addSwitchN64Connection(button) {
 const hid=navigator.hid;
 if(!hid){
  button.hidden=true;
  return;
 }
 hid.addEventListener('disconnect',({device})=>{
  if(device!==switchN64Device)return;
  switchN64Device=switchN64Actions=null;
  button.textContent='Connect Switch N64';
 });
 button.addEventListener('click',async ()=>{
  try{
   const [device]=await hid.requestDevice({filters:[{vendorId:0x057e,productId:0x2019}]});
   if(!device||device===switchN64Device)return;
   if(switchN64Device?.opened)await switchN64Device.close();
   switchN64Actions=null;
   if(!device.opened)await device.open();
   switchN64Device=device;
   button.textContent='Press an N64 button';
   device.oninputreport=({reportId,data})=>{
    if(device!==switchN64Device)return;
    const actions=decodeSwitchN64(reportId,data);
    if(actions){
     switchN64Actions=actions;
     button.textContent='Switch N64 connected';
    }
   };
  }catch(error){
   button.textContent='Retry Switch N64';
   button.title=error.message;
  }
 });
}

function readRawSN30(pad, pressed, axis) {
 const id = pad.id.toLowerCase();
 // Chromium uses "Vendor: … Product: …"; Firefox commonly uses "vid-pid-…".
 const hardware = /(?:vendor:\s*|^)([0-9a-f]{4})(?:\s+product:\s*|-)([0-9a-f]{4})\b/.exec(id);
 const vendor = hardware?.[1], product = hardware?.[2];
 const native = vendor === '2dc8' &&
  /^(?:3000|5103|6001|6101|9012|2862|ab20|2840|2100|2101)$/.test(product);
 const named = /\b8bitdo\s+(?:xbox (?:one )?)?sn30(?:\s+pro)?(?:$|\s+(?:gamepad|controller)\b)/.test(id) ||
  /\b8bitdo\s+sn30(?:\s+pro)?\s+\(/.test(id);
 if (!native && !(named && !hardware && pad.buttons.length >= 12)) return null;

 // DirectInput exposes HID button slots, including gaps. SDL's database lists
 // these by position with SDL_GAMECONTROLLER_USE_BUTTON_LABELS disabled.
 // XInput-shaped 2dc8:2100/2101 still have the raw DirectInput shoulder slots.
 const xboxFaces = product === '2100' || product === '2101';
 const hat = pad.axes[9];
 const hatStep = (hat + 1) * 3.5;
 const nearest = Math.round(hatStep);
 const direction = nearest >= 0 && nearest <= 7 && Math.abs(hatStep - nearest) < .15 ? nearest : -1;
 return {
  forward: axis(1) < -.35 || [0,1,7].includes(direction),
  back: axis(1) > .35 || [3,4,5].includes(direction),
  left: axis(0) < -.35 || [5,6,7].includes(direction),
  right: axis(0) > .35 || [1,2,3].includes(direction),
  run: pressed(xboxFaces ? 0 : 1),
  use: pressed(xboxFaces ? 1 : 0),
  fire: pressed(xboxFaces ? 3 : 4),
  cycle: pressed(xboxFaces ? 4 : 3),
  strafeLeft: pressed(6),
  strafeRight: pressed(7),
  automap: pressed(10),
  menu: pressed(11),
 };
}

// Standard profiles use face positions, so the printed Xbox, Sony, and SNES
// letters can differ. The fallback covers conventional generic USB layouts.
function readDoomController(pads = navigator.getGamepads?.() ?? []) {
 if(switchN64Actions)return switchN64Actions;
 const connected = Array.from(pads).filter(pad => pad && pad.connected !== false && pad.buttons.length);
 const pad = connected.find(pad => pad.buttons.some(button => button.pressed || button.value > .5) ||
   pad.axes.slice(0, 4).some(value => Math.abs(value) > .40)) ??
   connected.find(pad => pad.mapping === 'standard') ?? connected[0];
 if (!pad) return null;
 const standard = pad.mapping === 'standard';
 const compact = !standard && pad.buttons.length <= 8;
 const pressed = index => Boolean(pad.buttons[index]?.pressed || pad.buttons[index]?.value > .5);
 const axis = index => pad.axes[index] || 0;
 const dualStick = standard && pad.axes.length >= 4;
 // Some older DirectInput pads expose an eight-way hat on axis 9.
 const hat = !standard && pad.axes.length >= 10 ? pad.axes[9] : NaN;
 const direction = Number.isFinite(hat) && Math.abs(hat) <= 1.01 ? Math.round((hat+1)*3.5) : -1;
 if(/(?:057e.*2019|\bnso n64\b|\bn64 controller\b)/i.test(pad.id)){
  if(standard){
   return doom64Actions({
    a:pressed(0),b:pressed(1),z:pressed(6)||pressed(7),start:pressed(9),l:pressed(4),r:pressed(5),
    cUp:axis(3)<-.5,cDown:axis(3)>.5,cLeft:axis(2)<-.5,cRight:axis(2)>.5,
    up:pressed(12)||axis(1)<-.35,down:pressed(13)||axis(1)>.35,
    left:pressed(14)||axis(0)<-.35,right:pressed(15)||axis(0)>.35,
   });
  }
  const rawHat=pad.axes[9] ?? (pad.axes.length===3?pad.axes[2]:NaN);
  const step=(rawHat+1)*3.5;
  const d=Number.isFinite(rawHat)&&Math.abs(rawHat)<=1.01&&Math.abs(step-Math.round(step))<.2?Math.round(step):-1;
  const mac=typeof navigator!=='undefined'&&/Mac/i.test(navigator.platform||'');
  return doom64Actions({
   a:pressed(1),b:pressed(0),z:pressed(6),start:pressed(9),l:pressed(4),r:pressed(5),
   cUp:pressed(mac?2:7),cDown:pressed(mac?7:2),cLeft:pressed(3),cRight:pressed(8),
   up:axis(1)<-.35||[0,1,7].includes(d),down:axis(1)>.35||[3,4,5].includes(d),
   left:axis(0)<-.35||[5,6,7].includes(d),right:axis(0)>.35||[1,2,3].includes(d),
  });
 }
 if (!standard) {
  const sn30 = readRawSN30(pad, pressed, axis);
  if (sn30) return sn30;
 }
 return {
  forward: pressed(12) || axis(1) < -.35 || [0,1,7].includes(direction),
  back: pressed(13) || axis(1) > .35 || [3,4,5].includes(direction),
  left: pressed(14) || axis(dualStick ? 2 : 0) < -.35 || [5,6,7].includes(direction),
  right: pressed(15) || axis(dualStick ? 2 : 0) > .35 || [1,2,3].includes(direction),
  run: pressed(standard ? 0 : 1) || (standard && pressed(6)),
  use: pressed(standard ? 1 : 2) || (standard && pressed(11)),
  fire: pressed(standard ? 2 : 0) || (standard && pressed(7)),
  cycle: pressed(3),
  strafeLeft: pressed(4) || (dualStick && axis(0) < -.35),
  strafeRight: pressed(5) || (dualStick && axis(0) > .35),
  automap: pressed(compact ? 6 : 8),
  menu: pressed(compact ? 7 : 9),
 };
}
