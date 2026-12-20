'use strict';
const assert = require('node:assert/strict');
const {createHash} = require('node:crypto');
const {readFileSync, writeFileSync} = require('node:fs');
const {join} = require('node:path');
require('../r3000');
const {createR3000} = require('../r3000-bus');
const {Deck} = require('../machine');
const reportDir=process.env.RELAY_OUT || __dirname;
const fields = [
 'phase','packStart','packBytes','requestTick','completeTick','reads',
 'pictures','tic','levelTic','x','y','angle','health','kills','items',
 'zoneBytes','freeTotal','freeLargest','resident','maxResident','rng',
 'lastPictureTick','retries','maxPictureTicks','overBudget','ammo'
];
const hash = b => createHash('sha256').update(b).digest('hex');
function machine(file,sound=()=>{}){
 const bytes=readFileSync(join(reportDir,file+'.ptscd'));
 const requests=[];
 const deck=new Deck(bytes,sound,(_rom,mem)=>({
  vram:new Uint8Array(65536),
  tick(pads){
   const pad=pads[0]||0;
   const heartbeat=(mem[8]+1)&255;
   new DataView(mem.buffer).setUint16(0,pad,true);
   mem[0x800+heartbeat]=pad&255;
   mem[0x900+heartbeat]=pad>>>8;
   mem[0xa00+heartbeat]=(pads[1]||0)&255;
   mem[0xb00+heartbeat]=(pads[1]||0)>>>8;
   mem[0xc00+heartbeat]=pads[2]||0;
   mem[8]=heartbeat;
  }
 }),createR3000);
 const read=deck.requestRead.bind(deck);
 deck.requestRead=(lba,sectors,dst)=>{
  requests.push({tick:deck.frame,lba,sectors,dst});
  return read(lba,sectors,dst);
 };
 function state(){
  const result=Object.fromEntries(fields.map((k,i)=>[k,deck.dv.getUint32(0x400+i*4,true)]));
  if(result.phase===255)throw Error(Buffer.from(deck.mem.subarray(0x468,0x508)).toString().split('\0')[0]);
  return result;
 }
 function tick(input=0, extra=0){deck.tick([input,0,extra]);return state();}
 function cadence(){
  const keys=['enabled','anchor','lastFrame','tics','maxPendingFrames','stateHash'];
  return Object.fromEntries(keys.map((key,i)=>[key,deck.dv.getUint32(0x600+i*4,true)]));
 }
 function picture(){
  const out=new Uint32Array(deck.width*224);
  deck.scan(out);
  return Buffer.from(out.buffer);
 }
 return {deck,bytes,requests,state,tick,picture,cadence};
}
function boot(file){
 const m=machine(file);
 for(let i=0;i<420;i++){
  const s=m.tick();
  if(s.pictures){
   assert.equal(m.requests.length,1);
   const request=m.requests[0];
   assert.equal(request.lba,256);
   assert.equal(request.dst,s.packStart);
   const data=m.bytes.subarray(request.lba*2048,request.lba*2048+s.packBytes);
   assert.equal(hash(data),hash(m.deck.mem.subarray(s.packStart,s.packStart+s.packBytes)));
   const bootBytes=m.bytes.readUInt32LE(4);
   const executable=m.bytes.subarray(2048,2048+bootBytes);
   const entries=data.readUInt32LE(4), directory=data.readUInt32LE(8);
   for(let i=0;i<entries;i++){
    const at=directory+i*16, start=data.readUInt32LE(at), size=data.readUInt32LE(at+4);
    if(size>=1024)assert(!executable.includes(data.subarray(start,start+size)),'Large art lump was linked into boot code');
   }
   return m;
  }
 }
 throw Error('No picture after 420 frames: '+JSON.stringify(m.state()));
}
function route(m){
 let s,door1=-1,door2=-1;
 let snapshot=false;
 const pictures=[],inputs=[];
 let timingSamples=0;
 const fixed=!!m.cadence().enabled;
 const inputStartOffset=fixed?m.deck.frame-m.cadence().anchor:null;
 let last=m.state().pictures;
 for(let i=0;i<1500;i++){
  const old=m.state();
  const x=old.x/65536;
  let input=1;
  if(old.kills){
   input=16|1;
   const firstTrigger=fixed?198:217, secondTrigger=fixed?486:503;
   if(x>=firstTrigger&&door1<0)door1=old.levelTic;
   if(x>=secondTrigger&&door2<0)door2=old.levelTic;
   const at=x>=secondTrigger?door2:x>=firstTrigger&&x<289?door1:-100;
   if(fixed){
    // Wait before crossing. Applying Use inside the doorway can operate the
    // line on the far side and change the adjoining sector instead.
    if(at>=0&&old.levelTic-at<40)input=1|(old.levelTic-at<15?256:0);
    if(x>=766)input|=old.levelTic%28<14?256:0;
   }else{
    if(at>=0&&old.levelTic-at<40)input=1|(old.levelTic-at<4?256:0);
    if(x>=766)input=16|1|(old.levelTic%8<3?256:0);
   }
  }
  inputs.push(input);
  s=m.tick(input);
  const timing=m.cadence();
  if(timing.enabled&&s.phase===3&&timing.lastFrame>=timing.anchor){
   const elapsed=timing.lastFrame-timing.anchor;
   assert(Math.abs(timing.tics-(1+Math.floor(35*elapsed/60)))<=1,'35 Hz schedule lost tics');
   timingSamples++;
  }
  if(s.pictures!==last){
   pictures.push(s);
   last=s.pictures;
   if(s.x/65536>310&&s.x/65536<370&&!snapshot){
    snapshot=Buffer.from(m.picture());
   }
  }
  if(s.phase===4)break;
 }
 assert.equal(s.phase,4,'Scripted route did not reach the exit');
 assert.equal(s.kills,2);
 const sample=s=>[s.levelTic,s.x,s.y,s.angle,s.health,s.kills,s.items,s.rng,s.ammo];
 return {finish:s,samples:pictures.map(sample),pictures,snapshot,inputs,timingSamples,inputStartOffset};
}

function proveIndependentTiming(inputs, reference){
 const m=boot('Relay Service');
 m.deck.dv.setUint32(0x618,4,true);
 for(const pad of inputs)m.tick(pad);
 for(let i=0;i<60&&m.state().phase!==4;i++)m.tick(inputs.at(-1));
 assert.equal(m.state().phase,4,'Slow render run did not reach the exit');
 const cadence=m.cadence();
 assert.equal(cadence.tics,reference.tics,'Render delay changed exit tic');
 assert.equal(cadence.stateHash,reference.stateHash,'Render delay changed sampled simulation');
 return { extraTicksPerDraw:4, cadence,pictures:m.state().pictures };
}

function summarize(pictures){
 const pacing=pictures.slice(1).map((s,i)=>s.lastPictureTick-pictures[i].lastPictureTick);
 const sorted=[...pacing].sort((x,y)=>x-y);
 return {
  outputPictures:pictures.length,
  displayTicks:pacing.reduce((a,b)=>a+b,0),
  meanFps:60*pacing.length/pacing.reduce((a,b)=>a+b,0),
  medianFrameTicks:sorted[Math.floor(sorted.length*.5)],
  p95FrameTicks:sorted[Math.floor(sorted.length*.95)],
  deadlineMisses:pacing.filter(t=>t>3).length,
  maxFrameTicks:sorted.at(-1),
  peakNonPurgeableZone:Math.max(...pictures.map(s=>s.maxResident)),
  smallestFreeZoneBlock:Math.min(...pictures.map(s=>s.freeLargest)),
 };
}

function compareReference(filename){
 const reference=JSON.parse(readFileSync(filename,'utf8')).run;
 assert(reference.timing.enabled&&Number.isInteger(reference.inputStartOffset),
  'Reference must be a fixed-tic replay with a game-clock input offset');
 const m=machine('Relay Service');
 for(let i=0;i<600&&!m.cadence().enabled;i++)m.tick();
 const clock=m.cadence();
 assert(clock.enabled,'Comparison requires fixed 35 Hz mode');
 const firstInput=clock.anchor+reference.inputStartOffset;
 assert(m.deck.frame<=firstInput,'Reference starts before the target game clock could be observed');
 while(m.deck.frame<firstInput)m.tick();
 let last=m.state().pictures;
 const pictures=[];
 function observe(pad){
  const state=m.tick(pad);
  if(state.pictures!==last){
   last=state.pictures;
   pictures.push(state);
  }
 }
 for(const pad of reference.inputs)observe(pad);
 for(let i=0;i<60&&m.state().phase!==4;i++)observe(reference.inputs.at(-1));
 const timing=m.cadence();
 assert.equal(m.state().phase,4,'Comparison did not reach the exit');
 assert.equal(timing.tics,reference.timing.tics,'Profiles reached the exit on different game tics');
 assert.equal(timing.stateHash,reference.timing.stateHash,'A profile changed sampled simulation state');
 const result={reference:filename,referencePacing:reference.pacing,pacing:summarize(pictures),timing,
  stateMatches:true};
 writeFileSync(join(reportDir,'relay-comparison.json'),JSON.stringify(result,null,2)+'\n');
 console.log(JSON.stringify(result,null,2));
}

if(require.main===module && process.env.RELAY_REPLAY_IN){
 compareReference(process.env.RELAY_REPLAY_IN);
}else if(require.main===module){
 const m=boot('Relay Service');
 const cold=m.state();
 const variant=boot('Relay Service Variant');
 const bootA=m.bytes.subarray(2048,2048+m.bytes.readUInt32LE(4));
 const bootB=variant.bytes.subarray(2048,2048+variant.bytes.readUInt32LE(4));
 assert.equal(bootA.compare(bootB),0);
 const frameA=hash(m.picture()),frameB=hash(variant.picture());
 assert.notEqual(frameA,frameB);
 const one=route(m);
 const baseTiming=m.cadence();
 const delayedTiming=baseTiming.enabled?proveIndependentTiming(one.inputs,baseTiming):null;
 const repeat=route(boot('Relay Service'));
 assert.deepEqual(one.samples,repeat.samples,'Cold route diverged between runs');
 m.tick(8);
 for(let i=0;i<120&&m.state().phase!==3;i++)m.tick();
 assert.equal(m.state().retries,1,'Warm reset did not start');
 m.tick(0);
 const beforeWarm=m.state().pictures;
 for(let i=0;i<100&&m.state().pictures===beforeWarm;i++)m.tick();
 const warm=route(m);
 assert.equal(m.requests.length,1,'Warm route made a second CD request');
 assert.equal(warm.finish.phase,4);
 const evidence={
  bootHash:hash(bootA), discImageBytes:m.bytes.length, packHash:hash(m.deck.mem.subarray(cold.packStart,cold.packStart+cold.packBytes)),
  bootPicture:frameA, variantPicture:frameB, requests:m.requests, cold,
  run: { inputs:one.inputs, inputStartOffset:one.inputStartOffset, finish:one.finish,pacing:summarize(one.pictures), stateReplayHash:hash(JSON.stringify(one.samples)),
   timing:baseTiming,timingSamples:one.timingSamples,delayedTiming },
  warm: { finish:warm.finish,pacing:summarize(warm.pictures), newRequests:m.requests.length-1 },
 };
 writeFileSync(join(reportDir,'relay-results.json'),JSON.stringify(evidence,null,2)+'\n');
 if(one.snapshot)writeFileSync(join(reportDir,'relay-preview.rgba'),one.snapshot);
 console.log(JSON.stringify(evidence,null,2));
}
module.exports={machine,boot,hash,route};
