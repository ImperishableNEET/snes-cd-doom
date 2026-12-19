'use strict';
const {readFileSync} = require('node:fs');
const {join,resolve} = require('node:path');
const {createContext,runInContext} = require('node:vm');

const [tools,bankFile,songFile,sampledPcm]=process.argv.slice(2);
const {fieldMidiToMus}=require(join(resolve(tools),'midi.js'));
const wasm=readFileSync(join(tools,'wasmdoom-music-fs32.wasm'));
const synth=new WebAssembly.Instance(new WebAssembly.Module(wasm)).exports;
const rate=44100, chunk=sampledPcm?256:2048;
synth.wasmdoom_music_init(rate);

function copy(bytes){
 const address=synth.wasmdoom_music_alloc(bytes.length);
 if(!address)throw Error('Music synth allocation failed');
 new Uint8Array(synth.memory.buffer,address,bytes.length).set(bytes);
 return address;
}

const bank=readFileSync(bankFile);
const song=fieldMidiToMus(readFileSync(songFile));
if(!song)throw Error('Expected a MUS or MIDI score');
let instruments=bank, sampled, usedRecording=false;
const left=new Float32Array(chunk),right=new Float32Array(chunk);
if(sampledPcm){
 const context=createContext({});
 const files=[sampledPcm,...['recorded-bank-data.js','thrash-bank-data.js','demon-bank-data.js',
  'recorded-bank.js','sampled-mus.js'].map(name=>join(tools,name))];
 for(const file of files)runInContext(readFileSync(file,'utf8'),context,{filename:file});
 const {FieldSampledMus,fieldMusEvents,fieldQuietOplInstruments,FieldRecordedBank}=
  runInContext('({FieldSampledMus,fieldMusEvents,fieldQuietOplInstruments,FieldRecordedBank})',context);
 const events=fieldMusEvents(song);
 if(!events)throw Error('Could not decode the score for the sampled instruments');
 instruments=fieldQuietOplInstruments(bank,FieldRecordedBank.programs);
 sampled=new FieldSampledMus(rate,(...args)=>{
  const recording=FieldRecordedBank.select(...args);
  if(recording)usedRecording=true;
  return recording;
 });
 sampled.volume=15/16;
 sampled.play(events,false);
}
synth.wasmdoom_music_set_genmidi(copy(instruments),instruments.length);
synth.wasmdoom_music_register(1,copy(song),song.length);
synth.wasmdoom_music_set_volume(15);
synth.wasmdoom_music_play(1,0);

const blocks=[];
let frames=0, peak=0;
while(synth.wasmdoom_music_active()){
 const address=synth.wasmdoom_music_render(chunk);
 if(!address||frames>=rate*600)throw Error('Music synth failed to finish the score');
 const samples=new Float32Array(synth.memory.buffer,address,chunk*2).slice();
 if(sampled){
  for(let frame=0;frame<chunk;frame++){
   left[frame]=samples[2*frame];
   right[frame]=samples[2*frame+1];
  }
  sampled.render(left,right);
  for(let frame=0;frame<chunk;frame++){
   samples[2*frame]=left[frame];
   samples[2*frame+1]=right[frame];
  }
 }
 for(const sample of samples)peak=Math.max(peak,Math.abs(sample));
 blocks.push(samples);
 frames+=chunk;
}
if(sampled&&!usedRecording){
 process.stderr.write('No recorded instrument matches this score\n');
 process.exit(3);
}
if(!Number.isFinite(peak)||peak<0.001)throw Error('Rendered track is silent or invalid');
const pcm=Buffer.alloc(frames*4);
let offset=0;
for(const block of blocks){
 for(const sample of block){
  pcm.writeInt16LE(Math.round(sample*24575/peak),offset);
  offset+=2;
 }
}
process.stderr.write(`Score rendered to ${(frames/rate).toFixed(2)} seconds of stereo CD audio${sampled?' with sampled instruments':''}\n`);
process.stdout.write(pcm);
