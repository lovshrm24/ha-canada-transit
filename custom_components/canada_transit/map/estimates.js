import {localMap} from "./local.js?v=062";
import * as L from "./leaflet-src.esm.js";

const colors={"In service":"#076d94","Pull-out":"#067453","Pull-in":"#75459b","Possible deadhead":"#b74c0a","Layover":"#475569"};
export function historyLabel(h){
  const delta=Math.abs(h.delay);
  const diff=delta===0?"0 min delay":(delta<60?delta+" s":(delta/60).toFixed(1)+" min")+(h.delay<0?" early":" late");
  const label=h.method==="blended"?"API + history":h.used?"Local history":"Typical";
  const travel=h.origin?" · "+(h.seconds/60).toFixed(1)+" min from "+h.origin:"";
  return label+" · "+h.kind+" "+h.local+" · "+diff+travel+" · "+h.samples+" trips";
}
export class Estimates {
  constructor(host,getHass){
    this.host=host;
    this.getHass=getHass;
    this.rows=[];
    this.markers=new Map();
    host.innerHTML=`<link rel="stylesheet" href="${new URL("./leaflet.css",import.meta.url).href}">
    <style>
    #estimates:not([hidden]){flex:1;min-height:0;display:flex;flex-direction:column}
    #estimates .tools{padding:6px 12px;display:flex;gap:7px;flex-wrap:wrap;align-items:center}
    #estimates select{padding:8px;border:1px solid #8996a4;border-radius:6px}
    #estimates input{width:170px;border:1px solid #8996a4}
    #estimates .summary{font-size:13px;padding:4px 14px 8px}
    #estimates .canvas{flex:1;min-width:0;overflow:hidden;position:relative;min-height:195px;isolation:isolate;color:#18354a}
    #estimates .leaflet-container a{padding:0;color:#075675}
    #estimates .leaflet-popup-content{white-space:pre-line;max-height:210px;overflow:auto;line-height:1.5}
    #estimates .leaflet-control-zoom a{padding:0}
    #estimates .labels{font-size:12px;display:flex;flex-wrap:wrap;gap:10px;padding:8px 12px}
    #estimates .labels span{border-left:6px solid;padding-left:5px}
    #estimates .canvas .leaflet-pane,#estimates .canvas .leaflet-tile,#estimates .canvas .leaflet-marker-icon,#estimates .canvas .leaflet-pane>canvas{position:absolute;left:0;top:0}
    #estimates .stage{display:flex;flex:1;min-height:195px;overflow:hidden;min-width:0}
    #estimates aside{width:min(320px,35%);overflow:auto;padding:14px;line-height:1.45;background:var(--card-background-color,#fff)}
    #estimates .eta{font-size:24px;font-weight:bold;color:var(--primary-color,#006e68);margin:5px 0}
    #estimates aside h3{margin:0 0 6px;font-size:18px}
    #estimates aside h4{margin:12px 0 2px;font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:var(--secondary-text-color,#556677)}
    #estimates aside button{font-size:13px;margin:3px}
    #estimates aside .close{float:right;padding:3px 9px;font-size:18px}
    #estimates .plate{box-sizing:border-box;display:flex;flex-direction:column;align-items:center;justify-content:center;border:2px solid white;border-radius:6px;color:white;box-shadow:0 1px 4px #1238;line-height:13px;font:700 12px/13px system-ui;font-variant-numeric:tabular-nums}
    #estimates .deviation{position:absolute;top:100%;white-space:nowrap;background:#102a3c;color:white;font-size:10px;padding:1px 4px;border-radius:4px}
    #estimates .plate small{font-size:10px;font-weight:500}
    #estimates .plate.timed{border-color:#121e30}
    #estimates .plate:hover,#estimates .plate.selected{outline:3px solid #f8bf27;opacity:1!important}
    #estimates .plate:hover{z-index:100000!important}
    #estimates .plate.compact:not(.selected):not(:hover){scale:.36}
    #estimates.tracking .plate:not(.selected){visibility:hidden}
    @media(max-width:680px){#estimates .stage{flex-direction:column}#estimates aside{box-sizing:border-box;width:100%;max-height:40%;padding:8px}#estimates .canvas{min-height:115px}#estimates .labels{display:none}#estimates .tools{gap:3px}}
    @media(max-width:680px){
      #estimates.tracking .tools,#estimates.tracking .summary{display:none}
      #estimates.tracking aside{max-height:46%;padding:10px 14px}
      #estimates.tracking aside button{background:var(--secondary-background-color,#edf4f5)}
    }
    </style>
    <div class="tools"><strong>Winnipeg · Estimated 0.16.2</strong><input type="search" placeholder="Bus, run, route, garage" aria-label="Find bus or run">
    <select aria-label="Movement"><option value="">All movements</option></select>
    <select aria-label="Timing"><option value="">All estimates</option><option value="timed">Live timing</option><option value="historic">Local history</option><option value="assigned">Bus assigned</option><option value="base">Schedule timing</option></select>
    <button>Fit results</button><button class="reset">Reset map</button><button class="toggle">Compact markers</button></div><div class="summary" role="status">Loading Winnipeg schedules…</div>
    <div class="stage"><div class="canvas"></div><aside hidden></aside></div><div class="labels"></div>`;
    this.summary=host.querySelector(".summary");
    [this.phase,this.timing]=host.querySelectorAll("select");
    this.search=host.querySelector("input");
    for(const [name,color] of Object.entries(colors)){
      this.phase.add(new Option(name,name));
      const item=document.createElement("span");
      item.style.borderColor=color;item.textContent=name;
      host.querySelector(".labels").append(item);
    }
    for(const el of [this.search,this.phase,this.timing])el.oninput=()=>{if(this.departure)this.clearSelection();this.draw()};
    this.map=L.map(host.querySelector(".canvas"),{preferCanvas:true}).setView([49.89,-97.15],11);
    localMap(this.map);
    host.querySelector("button").onclick=()=>this.fit();
    host.querySelector(".reset").onclick=()=>{
      this.search.value=this.phase.value=this.timing.value="";
      this.clearSelection();
      this.draw();
      this.fit();
    };
    this.aside=host.querySelector("aside");
    this.overlay=L.featureGroup().addTo(this.map);
    const toggle=host.querySelector(".toggle");
    toggle.onclick=()=>{
      this.compact=!this.compact;
      toggle.textContent=this.compact?"Show labels":"Compact markers";
      this.draw();
    };
    this.resize=new ResizeObserver(()=>this.scheduleLayout());
    this.resize.observe(host.querySelector(".canvas"));
  }
  fit(){
    this.map.stop();
    this.map.invalidateSize({animate:false,pan:false});
    const pts=[...this.markers.values()].map(m=>m.getLatLng());
    if(pts.length){
      this.map.fitBounds(pts,{padding:[35,30],maxZoom:15,animate:false});
      this.fitted=true;
    }else this.map.setView([49.89,-97.15],11,{animate:false});
  }
  scheduleLayout(){
    cancelAnimationFrame(this.layout);
    this.layout=requestAnimationFrame(()=>{
      const el=this.map.getContainer();
      if(!el.clientWidth||!el.clientHeight||this.host.hidden)return;
      this.map.invalidateSize({animate:false});
      if(this.selected||this.departure)return;
      const bounds=this.map.getBounds();
      if(!this.fitted||this.markers.size&&![...this.markers.values()].some(m=>bounds.contains(m.getLatLng())))this.fit();
    });
  }
  start(departure=null){
    this.stop();
    this.clearSelection();
    if(departure){
      this.host.classList.add("tracking");
      this.search.value=this.phase.value=this.timing.value="";
      this.departure=departure;
      this.stopFitted=false;
      this.aside.hidden=false;
      this.aside.textContent="Finding route "+departure.route+" at stop "+departure.stop+"…";
    }
    this.checkAt=0;
    this.scheduleLayout();
    this.update();
    this.resume=()=>{if(!document.hidden){this.scheduleLayout();this.checkAt=0;this.update()}};
    document.addEventListener("visibilitychange",this.resume);
    this.timer=setInterval(()=>{this.updateCountdown();this.update()},5000);
  }
  stop(){
    this.generation=(this.generation||0)+1;this.pending=false;this.ticket=null;
    if(this.resume)document.removeEventListener("visibilitychange",this.resume);
    cancelAnimationFrame(this.motionFrame);this.motionFrame=null;
    clearInterval(this.timer);
    cancelAnimationFrame(this.layout);
  }
  animate(){
    if(this.motionFrame||document.hidden||this.host.hidden||!this.host.isConnected)return;
    const frame=now=>{
      this.motionFrame=null;
      if(document.hidden||this.host.hidden||!this.host.isConnected)return;
      const elapsed=(now-this.origin)/1000;
      if(!Number.isFinite(elapsed)||elapsed>46)return;
      if(!this.lastFrame||now-this.lastFrame>=32){
        this.lastFrame=now;
        const zoom=this.map.getZoom(),base=this.map.getPixelOrigin();
        for(const marker of this.markers.values()){
          const path=marker.row.motion;
          if(!path?.length||marker.finished)continue;
          let i=marker.segment;
          while(i+1<path.length&&path[i+1][0]<=elapsed)i++;
          marker.segment=i;
          const a=path[i],b=path[i+1]||a;
          const f=a===b?0:Math.min(1,Math.max(0,(elapsed-a[0])/(b[0]-a[0])));
          const point=L.latLng(a[1]+f*(b[1]-a[1]),a[2]+f*(b[2]-a[2]));
          const px=this.map.project(point,zoom).subtract(base);
          const el=marker.getElement();
          if(!el)continue;
          if(a===b||!marker.anchor||marker.anchor.zoom!==zoom||Math.abs(marker.anchor.x-px.x)>1||Math.abs(marker.anchor.y-px.y)>1){
            marker.setLatLng(point);
            marker.anchor={x:Math.round(px.x),y:Math.round(px.y),zoom};
          }
          el.style.translate=(px.x-marker.anchor.x)+"px "+(px.y-marker.anchor.y)+"px";
          marker.finished=a===b;
        }
      }
      this.motionFrame=requestAnimationFrame(frame);
    };
    this.motionFrame=requestAnimationFrame(frame);
  }
  async update(){
    if(this.pending||!this.host.isConnected||this.host.hidden||document.hidden||performance.now()<this.checkAt)return;
    this.checkAt=performance.now()+15000;
    this.pending=true;
    const generation=this.generation;
    try{
      const data=await this.getHass().callApi("GET","canada_transit/estimates"+this.stopQuery());
      if(this.generation!==generation)return;
      this.data=data;
      this.checkAt=performance.now()+Math.min(15,this.data.next_poll??15)*1000;
      const lag=Date.now()-1000*this.data.generated;
      this.origin=performance.now()-(lag>=0&&lag<90000?lag:0);
      this.rows=this.data.rows||[];
      this.draw();
    }catch(err){
      if(this.generation!==generation)return;
      this.rows=[];this.data={error:err?.status_code===403?"Ask an administrator to add you to Transit viewers.":"Map update failed. Check Transit viewer access or the integration logs."};this.draw();
    }finally{if(this.generation===generation)this.pending=false}
  }
  draw(){
    if(!this.data)return;
    const fresh=this.data.target?.update;
    if(this.departure&&fresh&&fresh.checked>(this.departure.checked||0)){
      Object.assign(this.departure,fresh,{bus:fresh.bus??this.departure.bus,history:fresh.history});
    }
    const active=new Set(),query=this.search.value.toLowerCase().trim();
    let timed=0,assigned=0,remembered=0,historical=0;
    for(const r of this.rows){
      if(this.phase.value&&this.phase.value!==r.phase)continue;
      const local=r.delay==null&&r.history?.used;
      if(this.timing.value==="assigned"&&r.bus==null||this.timing.value==="timed"&&r.delay==null||
         this.timing.value==="base"&&(r.delay!=null||local)||this.timing.value==="historic"&&!local)continue;
      if(![r.bus,r.run,r.route,r.garage].join(" ").toLowerCase().includes(query))continue;
      const id=r.service_date+"/"+r.run;
      active.add(id);
      if(r.delay!=null)timed++;
      if(local)historical++;
      if(r.bus!=null)assigned++;
      const indirect=r.bus!=null&&r.bus_source&&r.bus_source!=="Reported";
      if(indirect)remembered++;
      const delta=local?"H "+(r.history.delay>0?"+":"")+(r.history.delay/60).toFixed(1)+"m":r.delay==null?"":r.delay===0?"Est. 0 min":
        (Math.abs(r.delay)<60?Math.abs(r.delay)+"s":(Math.abs(r.delay)/60).toFixed(1)+"m")+(r.delay<0?" early":" late")+(r.zero_stop?" ?":"");
      const stopBus=this.departure&&this.data.target?.run===r.run&&this.data.target?.service_date===r.service_date&&this.data.target?.leg===r.leg?this.departure.bus:null;
      const title="Bus "+(r.bus??stopBus??"unassigned")+" · Run "+r.run+" · "+r.phase+" · "+(r.bus_source||"")+" · "+delta;
      let m=this.markers.get(id);
      if(!m){
        m=L.marker([r.lat,r.lon],{icon:L.divIcon({className:"plate",iconSize:[54,32],iconAnchor:[27,16]})})
          .addTo(this.map).on("click",()=>{
            if(this.departure&&this.selected===id)this.fitPair();
            else this.select(id);
          });
        this.markers.set(id,m);
      }
      m.row=r;
      m.segment=0;m.finished=false;m.anchor=null;
      m.getElement().style.translate="";
      m.setLatLng([r.lat,r.lon]);
      const el=m.getElement();
      el.title=title;
      el.setAttribute("aria-label",title);
      el.style.backgroundColor=colors[r.phase];
      el.classList.toggle("timed",r.delay!=null);
      el.classList.toggle("compact",!!this.compact);
      m.setZIndexOffset(r.bus!=null?1000:0);
      if(m.caption!==title){
        const line=document.createElement("small");
        line.textContent=r.run;
        el.replaceChildren(String(r.bus??stopBus??"—")+(indirect?"*":""),line);
        if(delta){
          const badge=document.createElement("span");
          badge.className="deviation";
          badge.textContent=delta;
          el.append(badge);
        }
        m.caption=title;
      }
    }
    for(const [id,m] of this.markers)if(!active.has(id)){m.remove();this.markers.delete(id)}
    this.animate();
    const stats=this.data.history;
    const learning=stats?.unavailable?"Local history unavailable":stats?historical+" using history (H) · "+stats.samples.toLocaleString()+" stop samples saved":"";
    this.summary.textContent=this.data.error||[active.size+" of "+this.rows.length+" runs",assigned+" with fleet number",remembered+" remembered or adjacent (*)",timed+" with live timing",learning,this.data.time+" Winnipeg",this.data.status,this.data.warning,"— = no assignment · Estimated positions"].filter(Boolean).join(" · ");
    if(!this.fitted&&this.markers.size)this.scheduleLayout();
    if(this.departure)this.focusDeparture();
    else if(this.selected){
      const r=this.markers.get(this.selected)?.row;
      if(!r)this.clearSelection();
      else if(this.signature!==this.sig(r))this.select(this.selected,false);
      else if(this.detail)this.showDetails(r);
    }
    this.highlight();
  }
  stopQuery(){
    const d=this.departure;
    const selected=this.markers.get(this.selected)?.row;
    if(!d&&!selected)return "";
    const p=new URLSearchParams();
    if(selected){
      p.set("watch",selected.run);
      p.set("day",selected.service_date);
    }
    if(d){
      p.set("stop",d.stop);
      p.set("scheduled",d.scheduled);
      p.set("route",d.route);
      if(d.route_number!=null)p.set("route_number",d.route_number);
      if(d.trip!=null)p.set("trip",d.trip);
    }
    return "?"+p;
  }
  updateCountdown(){
    const d=this.departure;
    if(!d||!this.countdown)return;
    const h=d.history?.used?d.history:null;
    const stamp=Date.parse(h?.eta||d.arrival||d.due);
    if(!Number.isFinite(stamp)){
      this.countdown.textContent="Time unavailable";
      this.when.textContent="";
      return;
    }
    const seconds=(stamp-Date.now())/1000;
    const estimated=d.arrival?d.arrival_estimated:d.delay_seconds!=null;
    const kind=(estimated?"Estimated ":"Scheduled ")+(d.arrival?"arrival":"departure");
    const time=(d.arrival?d.arrival_local:d.due_local)||new Date(stamp).toLocaleTimeString("en-CA",{timeZone:"America/Winnipeg",hour:"2-digit",minute:"2-digit",hour12:false});
    this.countdown.textContent=seconds < -60?"Time passed":seconds <= 30?"Due now":
      seconds < 60?"Under 1 min":Math.ceil(seconds/60)+" min away";
    this.when.textContent=h?historyLabel(h):kind+" · "+time+" Winnipeg";
  }
  addStopInfo(add,r){
    const d=this.departure,t=this.data.target;
    if(!d)return;
    this.countdown=add("div","");
    this.countdown.className="eta";
    this.when=add("div","");
    this.updateCountdown();
    if(d.history?.used){
      const arrival=d.history.kind==="arrival";
      const source=arrival?d.arrival_estimated:d.delay_seconds!=null;
      add("div",(source?"Winnipeg Transit ":"Scheduled ")+d.history.kind+" "+(arrival?d.arrival_local:d.due_local));
    }else if(d.history)add("div",historyLabel(d.history));
    add("strong","Stop "+d.stop+(t?.name?" · "+t.name:""));
    add("div","Route "+d.route+(t?.destination?" → "+t.destination:""));
    if(r){
      const same=t?.run===r.run&&t?.service_date===r.service_date;
      if(same&&t.leg>r.leg)add("div","This run is on an earlier trip. Your upcoming trip is shown in purple.");
      if(!same&&t?.points)add("div","The bus is on another run. Your scheduled trip is shown in purple.");
      if(!t?.run)add("div","Matched by fleet number only. The trip to your stop could not be confirmed.");
      if(d.bus!=null&&r.bus!=null&&String(d.bus)!==String(r.bus)){
        add("div","Stop lists bus "+d.bus+". Map assignment differs. Showing the scheduled run.");
      }
      if(r.nearby)add("div","Estimated near "+r.nearby);
      else add("div","Estimated position · "+r.phase);
      if(t?.point)add("button","Bus & stop").onclick=()=>this.fitPair();
    }
    add("button","Back to My stops").onclick=()=>this.host.getRootNode().querySelector("nav button").click();
  }
  fitPair(){
    const marker=this.markers.get(this.selected),p=this.data?.target?.point;
    if(!p)return;
    this.map.invalidateSize({pan:false});
    const bounds=L.latLngBounds([p]);
    if(marker)bounds.extend(marker.getLatLng());
    this.map.fitBounds(bounds,{padding:[56,42],maxZoom:16,animate:false});
  }
  paintStop(){
    const t=this.data.target,d=this.departure;
    if(!d||!t?.point)return;
    const r=this.markers.get(this.selected)?.row;
    if(t.points&&(!r||r.run!==t.run||r.service_date!==t.service_date||r.leg!==t.leg)){
      L.polyline(t.points,{color:"#8036aa",weight:5,opacity:.92,interactive:false,dashArray:t.approximate?"7 5":null}).addTo(this.overlay);
    }
    const text=document.createElement("b");
    text.textContent="Stop "+d.stop;
    L.circleMarker(t.point,{radius:9,color:"white",weight:3,fillColor:"#bd2359",fillOpacity:1})
      .bindTooltip(text,{permanent:true,direction:"bottom",offset:[0,10]}).addTo(this.overlay);
  }
  focusDeparture(){
    const d=this.departure,t=this.data.target;
    const matching=d.bus==null?[]:this.rows.filter(r=>r.bus!=null&&String(r.bus)===String(d.bus)
      &&(!t?.service_date||r.service_date===t.service_date)&&r.bus_source==="Reported");
    const run=t?.run?this.rows.find(r=>r.run===t.run&&r.service_date===t.service_date):null;
    let r=run;
    // Follow the exact active trip through swaps. Earlier trips may use another bus.
    if(run&&run.leg<t.leg&&run.bus!=null&&d.bus!=null&&String(run.bus)!==String(d.bus))r=null;
    if((!run||run.leg<t.leg)&&matching.length===1)r=matching[0];
    if(r&&this.markers.has(r.service_date+"/"+r.run)){
      const id=r.service_date+"/"+r.run;
      if(this.selected!==id||this.signature!==this.sig(r)){
        this.select(id,this.selected!==id,true);
      }else if(this.detail){
        this.showDetails(r);
      }
      return;
    }
    this.ticket=null;
    this.selected=null;
    this.detail=null;
    this.overlay.clearLayers();
    this.paintStop();
    this.aside.hidden=false;
    this.aside.replaceChildren();
    const add=(tag,text)=>{
      const el=document.createElement(tag);
      el.textContent=text;this.aside.append(el);return el;
    };
    add("button","Close").onclick=()=>this.clearSelection();
    add("h3",d.bus!=null?"Bus "+d.bus:"Route "+d.route);
    this.addStopInfo(add,null);
    add("div",this.data.error||t?.error||(t?.run?"No current position for this trip. Showing its scheduled route.":"Unable to match a unique trip. No bus position shown."));
    if(!this.stopFitted&&t?.point){
      this.stopFitted=true;
      requestAnimationFrame(()=>{
        if(!this.departure||this.selected)return;
        this.map.invalidateSize({pan:false});
        this.map.fitBounds(this.overlay.getBounds(),{padding:[48,36],maxZoom:15,animate:false});
      });
    }
  }
  sig(r){return [r.service_date,r.run,r.leg,r.phase,r.garage,r.out,r.back].join("/")}
  highlight(){
    for(const [id,m] of this.markers){
      const chosen=id===this.selected;
      m.getElement().classList.toggle("selected",chosen);
      m.setOpacity(!this.selected||chosen?1:0.14);
      m.setZIndexOffset(chosen?20000:m.row.bus!=null?1000:0);
    }
  }
  clearSelection(){
    this.host.classList.remove("tracking");
    this.departure=null;this.countdown=null;
    this.selected=null;
    this.ticket=null;
    this.detail=null;
    this.overlay.clearLayers();
    this.aside.hidden=true;
    this.highlight();
  }
  async select(id,fit=true,fromStop=false){
    if(!fromStop){
      this.departure=null;
      this.host.classList.remove("tracking");
    }
    const r=this.markers.get(id).row;
    const ticket=this.ticket={};
    if(this.selected!==id)this.whole=false;
    this.selected=id;
    this.signature=this.sig(r);
    this.detail=null;
    this.overlay.clearLayers();
    this.highlight();
    this.aside.hidden=false;
    this.showDetails(r);
    if(this.departure){
      this.paintStop();
      if(fit)requestAnimationFrame(()=>{if(this.ticket===ticket)this.fitPair()});
    }
    try{
      const d=await this.getHass().callApi("GET","canada_transit/estimates?run="+encodeURIComponent(r.run)+"&day="+encodeURIComponent(r.service_date));
      if(this.ticket!==ticket)return;
      this.detail=d;
      this.showDetails(this.markers.get(id).row);
      this.paint(fit);
    }catch{
      if(this.ticket===ticket)this.showDetails(r,true);
    }
  }
  paint(fit){
    const d=this.detail;
    this.overlay.clearLayers();
    const line=(points,color,weight,dashed=false)=>{
      if(points?.length>1)L.polyline(points,{color,weight,opacity:.95,interactive:false,dashArray:dashed?"7 6":null}).addTo(this.overlay);
    };
    if(this.whole){
      for(const pts of d.lines)line(pts,"#497592",3);
      for(const pts of d.links)line(pts,colors["Possible deadhead"],3,true);
      line(d.garages.pull_out,colors["Pull-out"],4,true);
      line(d.garages.pull_in,colors["Pull-in"],4,true);
    }
    line(d.current.points,"#fff",8);
    line(d.current.points,"#005eb8",5,d.current.approximate);
    const r=this.markers.get(this.selected).row;
    line(d.movement,colors[r.phase],5,true);
    this.paintStop();
    if(fit)requestAnimationFrame(()=>{
      if(this.detail!==d)return;
      this.map.invalidateSize();
      const bounds=this.overlay.getBounds().extend([r.lat,r.lon]);
      this.map.fitBounds(bounds,{padding:[38,38],maxZoom:15,animate:false});
    });
  }
  showDetails(r,failed=false){
    const pane=this.aside,d=this.detail;
    const scroll=pane.scrollTop;
    pane.replaceChildren();
    const add=(tag,text)=>{
      const el=document.createElement(tag);
      el.textContent=text;
      pane.append(el);
      return el;
    };
    const close=add("button","×");
    close.className="close";
    close.setAttribute("aria-label","Close details");
    close.onclick=()=>this.clearSelection();
    const target=this.data.target;
    const stopBus=this.departure&&target?.run===r.run&&target.leg===r.leg?this.departure.bus:null;
    add("h3","Bus "+(r.bus??stopBus??"unknown")+" · Run "+r.run);
    this.addStopInfo(add,r);
    add("div",r.phase+" · "+r.service_date);
    const secs=Math.abs(r.delay);
    const delta=[Math.floor(secs/60)?Math.floor(secs/60)+" min":"",secs%60?secs%60+" sec":""].filter(Boolean).join(" ");
    add("strong",r.delay==null?"No recent timing at the bus location":r.delay===0?"Stop estimate matches schedule":"Estimated "+delta+(r.delay>0?" late":" early"));
    if(r.history){
      add("div","Stop "+r.history.stop+" · "+historyLabel(r.history));
      if(r.history.used)add("div","H shows the predicted delay at the next scheduled stop. The marker follows the schedule.");
    }
    if(r.bus_age!=null){
      const mins=Math.floor(r.bus_age/60);
      const age=mins>=60?Math.floor(mins/60)+" h "+mins%60+" min":mins?mins+" min":r.bus_age+" s";
      add("div",(r.bus_source||"Trip")+" assignment · "+age+" ago");
      if(r.bus_source&&r.bus_source!=="Reported")add("div","* Last known or adjacent trip assignment. Vehicle may have changed.");
    }
    if(r.age!=null&&r.delay!=null)add("div","Stop "+r.stop+" · "+(r.timing_kind||"time")+" estimate · sampled "+r.age+" s ago");
    if(r.zero_stop)add("strong","Conflicting estimates · Stop "+r.zero_stop+" reported zero delay. Showing the earlier estimate while checking nearby stops.");
    if(r.phase==="In service")add("div","Nearby stops get priority while this bus is selected. Predictions can differ along the route.");
    if(d){
      add("h4","Route "+d.current.route);
      add("div",d.current.origin+" → "+d.current.destination);
      add("button",this.whole?"Show current trip":"Show whole run").onclick=()=>{
        this.whole=!this.whole;this.paint(true);this.showDetails(r);
      };
      add("button","Refit route").onclick=()=>this.paint(true);
      add("div","Blue shows the selected trip. Dashed lines are approximate.");
    }else{
      add("div",failed?"Route unavailable":"Loading route…");
      if(failed)add("button","Retry").onclick=()=>this.select(this.selected,true,!!this.departure);
    }
    add("h4","Assigned garage");
    add("div",r.garage||"Unknown");
    add("h4","Pull-out · "+(r.out||"Unknown"));
    add("div",d?.out_route||"No routing supplied");
    add("h4","Pull-in · "+(r.back||"Unknown"));
    if(d?.return_garage&&d.return_garage!==r.garage)add("div",d.return_garage);
    add("div",d?.in_route||"No routing supplied");
    if(d?.page)add("div","Run card · p. "+d.page);
    add("h4","Estimated position");
    add("div",r.method+" · No GPS");
    pane.scrollTop=scroll;
  }
}
