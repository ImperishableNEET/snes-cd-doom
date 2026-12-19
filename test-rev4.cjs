'use strict';
const assert=require('node:assert/strict');
const {machine}=require('./replay.cjs');

const m=machine('Relay Service');
const deck=m.deck;
const program=m.bytes.subarray(2048,2048+m.bytes.readUInt32LE(4));
assert(deck.residentBoot);
assert.equal(deck.bootReadyFrame,null);
assert.equal(deck.cpu.core.bus.readPrimary(0x08000000,4),undefined);
assert.equal(deck.cpu.pc,0x2000+program.readUInt32LE(12));
for(let i=0;i<6;i++){
 m.tick();
 assert.equal(deck.cpu.core.activeCycles,0);
}
while(deck.bootReadyFrame===null && deck.frame<1000)m.tick();
assert.notEqual(deck.bootReadyFrame,null);
assert.deepEqual(Buffer.from(deck.mem.subarray(0x2000,0x2000+program.length)),program);
assert.equal(deck.head,Math.ceil(program.length/2048)+1);

const target=0x40000;
const texture=0x41000;
const colormap=0x43000;
const descriptors=0x44000;
for(let i=0;i<4096;i++)deck.mem[texture+i]=i&255;
for(let i=0;i<256;i++)deck.mem[colormap+i]=255-i;
const column=[0,target,texture,colormap,3,0,0,65536,0];
const span=[1,target+1,texture,colormap,3,0,65536,65536,65536];
[...column,...span].forEach((v,i)=>deck.dv.setUint32(descriptors+4*i,v,true));
deck.write(0xffff0010,descriptors);
deck.write(0xffff0014,2);
const cycles=deck.cost;
deck.write(0xffff0000,18);
assert.deepEqual([deck.mem[target],deck.mem[target+320],deck.mem[target+640]],[255,254,253]);
assert.deepEqual([...deck.mem.subarray(target+1,target+4)],[191,126,61]);
assert.equal(deck.cost-cycles,48);
deck.mem[target]=0;
deck.dv.setUint32(descriptors+9*4,2,true);
assert.throws(()=>deck.write(0xffff0000,18),/operand range/);
assert.equal(deck.mem[target],0);
console.log('PASS • timed resident boot, disabled ROM aperture, indexed raster output and validation');
