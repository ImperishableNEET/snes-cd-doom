'use strict';

// Translate standard MIDI timing to the original 140 Hz Doom music clock.
// The OPL core and the sample bank then consume the same MUS event stream.
function fieldMidiToMus(bytes){
 if(bytes.length<14||bytes[0]!==77||bytes[1]!==84||bytes[2]!==104||bytes[3]!==100)return bytes;
 const view=new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength);
 const header=view.getUint32(4),format=view.getUint16(8),tracks=view.getUint16(10),division=view.getUint16(12);
 if(header<6||header>bytes.length-8||format>1||!tracks||!division||division&32768)return null;
 const events=[];
 let position=header+8,lastTick=0,channelMask=0;
 const controllers={0:1,1:2,7:3,10:4,11:5,91:6,93:7,64:8,67:9};
 const system={120:10,123:11,126:12,127:13,121:14};
 const push=(tick,kind,channel,...values)=>{
  channelMask|=1<<channel;
  events.push({tick,event:[kind<<4|channel,...values]});
 };
 function variable(end){
  let result=0;
  for(let n=0;n<4&&position<end;n++){
   const byte=bytes[position++];
   result=result*128+(byte&127);
   if(!(byte&128))return result;
  }
  throw Error('Invalid MIDI variable length');
 }
 try{
  for(let track=0;track<tracks;track++){
   if(position+8>bytes.length||view.getUint32(position)!==0x4d54726b)return null;
   const end=position+8+view.getUint32(position+4);
   if(end>bytes.length)return null;
   position+=8;
   let tick=0,running=0;
   while(position<end){
    tick+=variable(end);
    let status=bytes[position];
    if(status>=128)position++;
    else if(running)status=running;
    else return null;
    if(status===255){
     if(position>=end)return null;
     const kind=bytes[position++],length=variable(end);
     if(position+length>end)return null;
     if(kind===81&&length===3)events.push({tick,tempo:(bytes[position]<<16|bytes[position+1]<<8|bytes[position+2])||1});
     position+=length;
     if(kind===47)break;
     continue;
    }
    if(status===240||status===247){
     running=0;
     const length=variable(end);
     if(position+length>end)return null;
     position+=length;
     continue;
    }
    if(status>=240)return null;
    running=status;
    const channel=status&15,type=status>>4,count=(type===12||type===13)?1:2;
    if(position+count>end)return null;
    const a=bytes[position],b=count===2?bytes[position+1]:0;
    if(a>=128||b>=128)return null;
    position+=count;
    const musChannel=channel===9?15:channel>9?channel-1:channel;
    if(type===8||(type===9&&!b))push(tick,0,musChannel,a);
    else if(type===9)push(tick,1,musChannel,a|128,b);
    else if(type===12)push(tick,4,musChannel,0,a);
    else if(type===14)push(tick,2,musChannel,(a|b<<7)>>6);
    else if(type===11&&Object.hasOwn(controllers,a))push(tick,4,musChannel,controllers[a],b);
    else if(type===11&&Object.hasOwn(system,a))push(tick,3,musChannel,system[a]);
   }
   lastTick=Math.max(lastTick,tick);
   position=end;
  }
 }catch{return null;}
 events.sort((a,b)=>a.tick-b.tick);
 const groups=[];
 let last=0,time=0,tempo=500000;
 for(const {tick,event,tempo:change} of events){
  time+=(tick-last)*tempo/division;
  last=tick;
  if(change){tempo=change;continue;}
  const step=Math.round(time*140/1e6);
  if(groups.at(-1)?.step!==step)groups.push({step,events:[]});
  groups.at(-1).events.push(event);
 }
 if(!groups.length)return null;
 if(groups[0].step>0)groups.unshift({step:0,events:[[0x3e,11]]});
 const endStep=Math.max(groups.at(-1).step+1,Math.round((time+(lastTick-last)*tempo/division)*140/1e6));
 const encoded=[];
 for(const [index,group] of groups.entries()){
  for(const event of group.events)encoded.push(...event);
  encoded[encoded.length-group.events.at(-1).length]|=128;
  let ticks=(groups[index+1]?.step??endStep)-group.step;
  const delta=[ticks&127];
  while(ticks>=128){ticks=Math.floor(ticks/128);delta.unshift(ticks&127|128);}
  encoded.push(...delta);
  if(encoded.length>=65535)return null;
 }
 encoded.push(96);
 const result=new Uint8Array(16+encoded.length);
 result.set([77,85,83,26,encoded.length&255,encoded.length>>8,16,0]);
 result[8]=Array.from({length:15},(_,n)=>(channelMask>>n)&1).reduce((a,b)=>a+b,0);
 result.set(encoded,16);
 return result;
}

function fieldPrepareScores(wad){
 const header=new DataView(wad.buffer,wad.byteOffset,wad.byteLength);
 const count=header.getUint32(4,true),directory=header.getUint32(8,true);
 const entries=[];
 let extra=0;
 const names=new TextDecoder();
 for(let index=0;index<count;index++){
  const row=directory+16*index;
  const name=names.decode(wad.subarray(row+8,row+16)).split('\0')[0];
  if(!name.startsWith('D_'))continue;
  const start=header.getUint32(row,true),size=header.getUint32(row+4,true);
  const source=wad.subarray(start,start+size);
  const bytes=fieldMidiToMus(source);
  if(bytes&&bytes!==source){entries.push({index,bytes});extra+=bytes.length;}
 }
 if(!entries.length)return wad;
 const result=new Uint8Array(wad.length+extra+count*16);
 result.set(wad);
 const nextDirectory=wad.length+extra;
 result.set(wad.subarray(directory,directory+count*16),nextDirectory);
 const view=new DataView(result.buffer);
 view.setUint32(8,nextDirectory,true);
 let write=wad.length;
 for(const {index,bytes} of entries){
  view.setUint32(nextDirectory+16*index,write,true);
  view.setUint32(nextDirectory+16*index+4,bytes.length,true);
  result.set(bytes,write);write+=bytes.length;
 }
 return result;
}

if(typeof module!=='undefined')module.exports={fieldMidiToMus,fieldPrepareScores};
