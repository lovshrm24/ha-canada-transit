import * as L from "./leaflet-src.esm.js";
import roads from "./streets.js";

// Index at zoom 11. Coordinates are projected only once per panel session.
let buckets;
function indexRoads(){
  buckets=new Map();
  for(const [rank,name,lines] of roads){
    for(const line of lines){
      const points=[],bounds=L.bounds([]);
      for(let i=0;i<line.length;i+=2){
        const p=L.CRS.EPSG3857.latLngToPoint(L.latLng(49+line[i]/1e6,-98+line[i+1]/1e6),11);
        points.push(p);
        bounds.extend(p);
      }
      if(points.length<2)continue;
      const segment={points,bounds,rank,name};
      for(let x=Math.floor((bounds.min.x-6)/256);x<=Math.floor((bounds.max.x+6)/256);x++){
        for(let y=Math.floor((bounds.min.y-6)/256);y<=Math.floor((bounds.max.y+6)/256);y++){
          const id=x*2048+y;
          if(!buckets.has(id))buckets.set(id,[]);
          buckets.get(id).push(segment);
        }
      }
    }
  }
}
const Streets=L.GridLayer.extend({
  createTile({x,y,z}){
    const canvas=document.createElement("canvas"),scale=2**(z-11);
    canvas.width=canvas.height=512;
    const c=canvas.getContext("2d");
    c.scale(2,2);
    c.fillStyle="#e5eee9";
    c.fillRect(0,0,256,256);
    const paths=[new Path2D(),new Path2D(),new Path2D()],texts=[];
    const baseX=x*256,baseY=y*256;
    const seen=new Set(),names=new Set();
    for(let bx=Math.floor(x/scale);bx<Math.ceil((x+1)/scale);bx++){
      for(let by=Math.floor(y/scale);by<Math.ceil((y+1)/scale);by++){
        for(const seg of buckets.get(bx*2048+by)||[]){
          if(seen.has(seg))continue;
          seen.add(seg);
          const {bounds,rank,points,name}=seg;
          if(bounds.min.x*scale>baseX+262||bounds.max.x*scale<baseX-6||
             bounds.min.y*scale>baseY+262||bounds.max.y*scale<baseY-6)continue;
          const path=paths[rank];
          let last;
          for(const point of points){
            const px=point.x*scale-baseX,py=point.y*scale-baseY;
            if(!last)path.moveTo(px,py);
            else {
              path.lineTo(px,py);
              if(name&&!names.has(name)&&z>=[15,13,10][rank]){
                const dx=px-last[0],dy=py-last[1];
                const midX=(px+last[0])/2,midY=(py+last[1])/2;
                const tx=Math.max(55,Math.min(201,midX)),ty=Math.max(14,Math.min(242,midY));
                if(Math.abs(tx-midX)<45&&Math.abs(ty-midY)<12&&Math.hypot(dx,dy)>Math.min(20,scale*4)
                  && !texts.some(t=>Math.abs(t.x-tx)<108&&Math.abs(t.y-ty)<35)){
                  texts.push({name,x:tx,y:ty,rank});names.add(name);
                }
              }
            }
            last=[px,py];
          }
        }
      }
    }
    c.lineJoin=c.lineCap="round";
    for(let i=0;i<3;i++){
      const width=Math.min(10,[0.45,1,2][i]*Math.max(.7,2**((z-11)/3)));
      c.strokeStyle="#bacac6";c.lineWidth=width+0.8;c.stroke(paths[i]);
      c.strokeStyle=["#fbfcfc","#fff","#ffdb92"][i];c.lineWidth=width;c.stroke(paths[i]);
    }
    c.textAlign="center";c.textBaseline="middle";c.lineWidth=3;
    for(const t of texts){
      c.font=(t.rank===2?"bold ":"")+"11px sans-serif";
      c.strokeStyle="#ffffff";c.fillStyle="#364b59";
      c.strokeText(t.name,t.x,t.y,100);c.fillText(t.name,t.x,t.y,100);
    }
    return canvas;
  }
});
export function localMap(map){
  if(!buckets)indexRoads();
  new Streets({minZoom:9,maxZoom:19,noWrap:true,
    attribution:'<a href="https://data.winnipeg.ca/d/ngsx-caav" target="_blank" rel="noopener">City of Winnipeg · Road Network</a>'}).addTo(map);
}
