(function (root, build) {
  const data = build();
  if (typeof module === 'object' && module.exports) module.exports = data;
  else root.remixData = data;
}(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  const clips = [
    {id:'a', name:['通勤出门','Morning commute'], shots:[0,3,5], lines:[
      ['早上出门，我会顺手带上这只杯子。','I grab this mug as I head out in the morning.'],
      ['单手就能打开，拿取很顺手。','The lid flips open with one hand.'],
      ['下次出门，也可以把它带上。','Try taking it with you the next time you head out.']]},
    {id:'b', name:['办公室桌面','At the desk'], shots:[1,4,0], lines:[
      ['坐到桌前，我习惯先留好一杯水。','Before I get to work, I put a drink on my desk.'],
      ['杯身能放进包侧，桌面也不占地方。','The slim mug fits in a bag pocket or on a desk.'],
      ['如果你也常在外面跑，可以试试。','Give it a try if you spend a lot of time on the go.']]},
    {id:'c', name:['轻装随行','Traveling light'], shots:[2,5,1], lines:[
      ['只带一个小包出门时，我会选这只杯子。','When I’m taking just a small bag, I pick this mug.'],
      ['装进包里，想喝的时候顺手拿出来。','Slip it in your bag and grab it when you want a drink.'],
      ['想轻装出门，可以从这只开始。','If you want to travel light, this is a good place to start.']]}
  ].map((v,i)=>({...v,num:i+1,lead:[.4,.8,1.2][i],file:'remix-media/source-'+v.id+'.mp4', segments:v.lines.map((line,j)=>({role:j,line,start:[.4,.8,1.2][i]+4*j,end:[.4,.8,1.2][i]+4*(j+1),shot:v.shots[j]}))}));
  const specs=[
    ['commute',['通勤随行','Daily commute'],['a','b','c']],
    ['light',['轻装出门','Travel light'],['c','a','b']],
    ['desk',['办公室续水','Desk refill'],['b','c','a']]
  ];
  const versions=specs.map(([id,title,order],i)=>({
    id,title,num:i+1,file:'remix-media/cut-'+id+'.mp4', duration:12,
    rows:order.map((key,idx)=>{
      const source=clips.find(c=>c.id===key), s=source.segments[idx];
      return {source, ...s, cutStart:idx*4,cutEnd:(idx+1)*4};
    })
  }));
  const poster=n=>'remix-media/shot-'+n+'.webp';
  const time = (s) => {
    const d=Math.round(Math.max(0,s)*10);
    return String(Math.floor(d/600)).padStart(2,'0')+':'+String(Math.floor(d/10)%60).padStart(2,'0')+'.'+String(d%10);
  };
  const activeIndex=(t, rows)=>Math.max(0, rows.findLastIndex(r=>t+0.005>=r.cutStart));
  const buildManifest=(v,lang)=>({schemaVersion:1,kind:'prepared-demo',version:v.id,title:v.title[lang],
    duration:v.duration,movie:v.file,segments:v.rows.map(r=>({role:['hook','product','cta'][r.role],text:r.line[lang],
      result:{in:r.cutStart,out:r.cutEnd},source:{video:r.source.file,in:r.start,out:r.end}}))});
  return {clips,versions,poster,time,activeIndex,buildManifest};
}));
