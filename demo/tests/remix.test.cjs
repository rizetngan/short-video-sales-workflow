const assert=require('node:assert/strict');
const test=require('node:test');
const fs=require('node:fs');
const path=require('node:path');
const { clips,versions,poster,time,activeIndex,buildManifest }=require('../remix-data.js');
test('the localized entry points, runtime and styles exist',()=>{
 for(const entry of ['index.html','en.html']) {
  const s=fs.readFileSync(path.join(__dirname,'..',entry),'utf8');
  for(const x of ['remix.css','remix.js','remix-data.js'])assert.ok(s.includes(x));
 }
});
test('every cut covers its runtime without gaps, with original file and offset',()=>{
 const stamp=new Set();
 for(const v of versions){
  assert.equal(v.rows[0].cutStart,0);
  assert.equal(v.rows.at(-1).cutEnd,v.duration);
  for(const [i,r] of v.rows.entries()){
   assert.equal(r.role,i);
   assert.ok(Math.abs((r.end-r.start)-(r.cutEnd-r.cutStart))<1e-7);
   assert.notEqual(r.start,r.cutStart);
   assert.equal(r.source.segments[i].line,r.line);
   assert.notEqual(r.line[0],r.line[1]);
   for(const file of [v.file,r.source.file,poster(r.shot)])assert.ok(fs.statSync(path.join(__dirname,'..',file)).size>100);
   if(i)assert.equal(v.rows[i-1].cutEnd,r.cutStart);
  }
  stamp.add(v.rows.map(r=>r.source.id).join(''));
 }
 assert.equal(stamp.size,versions.length);
});
test('playback positions and portable manifest agree with the camera source',()=>{
 const v=versions[0], r=v.rows[1];
 assert.equal(time(4.8),'00:04.8');
 assert.equal(time(62.4),'01:02.4');
 for(const [s,i] of [[0,0],[3.8,0],[4,1],[7.8,1],[8,2],[12,2]])assert.equal(activeIndex(s,v.rows),i);
 const m=buildManifest(v,0);
 assert.equal(m.segments[1].source.in,r.start);
 assert.equal(m.segments[1].result.in,r.cutStart);
 assert.equal(m.segments[1].source.video,r.source.file);
 assert.equal(m.segments[1].text,r.line[0]);
 assert.equal(new Set(clips.map(r=>r.lead)).size,3);
});
test('browser assembly builds the result from the embedded originals for each script',()=>{
 const {assemble,layout}=require('../remix-assemble.js');
 global.window=globalThis;
 require('../remix-media/inputs.js');
 assert.deepEqual(Object.keys(global.remixInputMedia),clips.map(c=>c.id));
 for(const v of versions){
  for(const part of v.rows){
   const src=layout(Buffer.from(global.remixInputMedia[part.source.id],'base64'));
   assert.equal(src.fragments.length,4);
  }
  const parts=assemble(v.rows,global.remixInputMedia);
  assert.equal(parts.length,5);
  assert.deepEqual(parts.slice(0,2).map(part=>Buffer.from(part.subarray(4,8)).toString()),['ftyp','moov']);
  assert.ok(parts.slice(2).every(part=>part.byteLength>24));
 }
 assert.throws(()=>assemble([versions[0].rows[0]],global.remixInputMedia),/complete/);
 delete global.window;
 delete global.remixInputMedia;
});
