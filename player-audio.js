'use strict';

// Render the deck's CD audio and sample RAM voices.
function makePlayerAudio() {
 let context, output;
 let muted=false;
 let musicSource, pendingMusic, pendingVoiceDeck;
 const voices = Array(16).fill(null);
 const cdBuffers = new WeakMap();

 function stop(slot) {
  const voice = voices[slot];
  if (!voice) return;
  voices[slot] = null;
  voice.source.stop();
 }

 function stopAll() {
  stopMusic();
  pendingVoiceDeck=null;
  for (let slot = 0; slot < voices.length; slot++) stop(slot);
 }

 async function unlock() {
  if (!context) {
   context = new AudioContext();
   output=context.createGain();
   output.gain.value=muted?0:1;
   output.connect(context.destination);
  }
  await context.resume();
  if (pendingMusic && !musicSource) startMusic(...pendingMusic);
  if (pendingVoiceDeck) {
   const deck=pendingVoiceDeck;
   pendingVoiceDeck=null;
   for (const voice of deck.cdAudio.voices) if (voice) startVoice(deck,voice);
  }
 }

 function pause() {
  if (context?.state === 'running') context.suspend();
 }

 function setMuted(value) {
  muted=value;
  if(output)output.gain.value=value?0:1;
 }

 function stopMusic() {
  pendingMusic = null;
  if (musicSource) {
   musicSource.stop();
   musicSource = null;
  }
 }

 function startMusic(deck, cd) {
  if (!cd.emitting || !cd.active) return;
  const entry = cd.tracks[cd.number - 2];
  if (!cdBuffers.has(deck)) cdBuffers.set(deck, new WeakMap());
  const buffers = cdBuffers.get(deck);
  if (!buffers.has(entry)) {
   const data = new DataView(deck.disc.buffer, deck.disc.byteOffset + deck.end + entry.offset * 4,
                             entry.frames * 4);
   const buffer = context.createBuffer(2, entry.frames, 44100);
   for (let channel = 0; channel < 2; channel++) {
    const output = buffer.getChannelData(channel);
    for (let i = 0; i < entry.frames; i++) output[i] = data.getInt16(i * 4 + channel * 2, true) / 32768;
   }
   buffers.set(entry, buffer);
  }
  const source = context.createBufferSource();
  source.buffer = buffers.get(entry);
  // Buffered discs queue across the loop boundary while the drive seeks back.
  source.loop = deck.bufferedAudio && cd.loop;
  if(source.loop)source.loopStart=cd.startPosition/44100;
  const gain = context.createGain();
  gain.gain.value = 0.42;
  source.connect(gain).connect(output);
  musicSource = source;
  source.onended = () => { if (musicSource === source) musicSource = null; };
  source.start(0, cd.position / 44100);
 }

 function sound(type, deck, params) {
  if (type === 'stop') { stopAll(); return; }
  if (type === 'cdstop') { stopMusic(); return; }
  if (type === 'cdda') {
   stopMusic();
   pendingMusic = [deck, params];
   if (context?.state === 'running') startMusic(deck, params);
   return;
  }
  if (type === 'voiceStop') { stop(params); return; }
  if (type === 'voiceMix') {
   const voice = voices[params.slot];
   if (voice) {
    voice.volume.gain.value = params.gain / 255;
    voice.pan.pan.value = params.pan / 127.5 - 1;
   }
   return;
  }
  if (type !== 'voice') return;
  if (context?.state !== 'running') {
   if(deck.cdAudio)pendingVoiceDeck=deck;
   return;
  }
  startVoice(deck,params);
 }

 function startVoice(deck,{slot, start, n, hz, vol, pan, loop, position=0}) {
  stop(slot);
  const source = context.createBufferSource();
  source.buffer=makeSampleVoiceBuffer(context,deck.pcm,start,n,hz,loop);
  source.loop = Boolean(loop);
  const volume = context.createGain();
  volume.gain.value = vol / 255;
  const panner = context.createStereoPanner();
  panner.pan.value = pan / 127.5 - 1;
  source.connect(volume).connect(panner).connect(output);
  voices[slot] = {source,volume,pan:panner};
  source.onended = () => { if (voices[slot]?.source === source) voices[slot] = null; };
  source.start(0,position/hz);
 }

 return {sound, unlock, pause, setMuted, stopAll, stopMusic};
}
