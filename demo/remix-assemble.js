'use strict';
(function (root,factory) {
 const api=factory();
 if(typeof module==='object'&&module.exports)module.exports=api;else root.remixAssembly=api;
})(globalThis,function(){
 // These readers accept only the single-track fragmented MP4s bundled with this demo.
 function boxes(bytes,start=0,end=bytes.length){
   const view=new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength), result=[];
   while(start+8<=end){
     const size=view.getUint32(start);
     if(size<8||size>end-start)throw Error('Invalid bundled fragment');
     const type=String.fromCharCode(...bytes.subarray(start+4,start+8));
     result.push({type,start,end:start+size,payload:start+8});
     start+=size;
   }
   if(start!==end)throw Error('Incomplete bundled fragment');
   return result;
 }
 function field(parts,type){
   const p=parts.find(x=>x.type===type);
   if(!p)throw Error('Missing '+type);
   return p;
 }
 function layout(bytes){
   const top=boxes(bytes), headers=top.filter(p=>p.type==='ftyp'||p.type==='moov');
   const fragments=top.flatMap((p,i)=>{
     if(p.type!=='moof')return [];
     const m=top[i+1];
     if(m?.type!=='mdat')throw Error('Missing sample data');
     return [{start:p.start,end:m.end}];
   });
   if(headers.length!==2||fragments.length!==4)throw Error('Unexpected bundled video layout');
   const moov=field(headers,'moov'), trak=field(boxes(bytes,moov.payload,moov.end),'trak');
   const mdia=field(boxes(bytes,trak.payload,trak.end),'mdia');
   const mdhd=field(boxes(bytes,mdia.payload,mdia.end),'mdhd');
   const width=bytes[mdhd.payload]===1?20:12;
   const timescale=new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength).getUint32(mdhd.payload+width);
   if(!timescale)throw Error('Invalid track clock');
   return {bytes,headers,fragments,timescale};
 }
 function rebase(chunk,id,base){
   const view=new DataView(chunk.buffer,chunk.byteOffset,chunk.byteLength);
   const moof=field(boxes(chunk),'moof');
   const fields=boxes(chunk,moof.payload,moof.end);
   const mfhd=field(fields,'mfhd'), traf=field(fields,'traf');
   const tfdt=field(boxes(chunk,traf.payload,traf.end),'tfdt');
   view.setUint32(mfhd.payload+4,id);
   if(view.getUint8(tfdt.payload)===1)view.setBigUint64(tfdt.payload+4,BigInt(base));
   else view.setUint32(tfdt.payload+4,base);
   return chunk;
 }
 function bytes64(s){
   const raw=atob(s);
   return Uint8Array.from(raw,c=>c.charCodeAt(0));
 }
 function assemble(rows,inputs){
   if(rows.length!==3||!rows.every((r,i)=>r.role===i))throw Error('A complete, ordered script is required');
   const srcs=new Map([...new Set(rows.map(r=>r.source.id))].map(id=>[id,layout(bytes64(inputs[id]))]));
   const first=srcs.get(rows[0].source.id);
   const parts=first.headers.map(h=>first.bytes.slice(h.start,h.end));
   let playhead=0;
   for(const [i,row] of rows.entries()){
     const src=srcs.get(row.source.id);
     if(src.timescale!==first.timescale)throw Error('Incompatible bundled video clocks');
     const f=src.fragments[row.role+1];
     parts.push(rebase(src.bytes.slice(f.start,f.end),i+1,Math.round(playhead*src.timescale)));
     playhead+=row.end-row.start;
   }
   return parts;
 }
 return {assemble,layout};
});
