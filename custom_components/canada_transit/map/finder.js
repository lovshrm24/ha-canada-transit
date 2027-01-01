import {localMap} from "./local.js?v=062";
import * as L from "./leaflet-src.esm.js";

// All route and proximity searches run locally on the user's device.
const node=(tag,cls="",text="")=>{
  const el=document.createElement(tag);
  el.className=cls;
  el.textContent=text;
  return el;
};
function button(label,fn,cls=""){
  const el=node("button",cls,label);
  el.type="button";
  el.onclick=fn;
  return el;
}
// The board provides offset-aware timestamps in Winnipeg local time.
const time=s=>s.slice(11,16);
const order=(a,b)=>a.localeCompare(b,"en",{numeric:true});
const rad=n=>n*Math.PI/180;
export function metres(lat,lon,y,x){
  const h=Math.sin(rad(y-lat)/2)**2+Math.cos(rad(lat))*Math.cos(rad(y))*Math.sin(rad(x-lon)/2)**2;
  return 12742000*Math.asin(Math.min(1,Math.sqrt(h)));
}
function badge(route,id){
  const el=node("span","badge",route?.label||id);
  if(/^[a-f0-9]{6}$/i.test(route?.color)){
    el.style.backgroundColor="#"+route.color;
    if(/^[a-f0-9]{6}$/i.test(route.text))el.style.color="#"+route.text;
    if(route.color.toUpperCase()==="FFFFFF")el.style.boxShadow="inset 0 0 0 1.5px currentColor";
  }
  return el;
}
const matches=(q,...fields)=>q.trim().toLowerCase().split(/\s+/).every(term=>fields.join(" ").toLowerCase().includes(term));

function validPoint(lat,lon){
  return Number.isFinite(lat)&&Number.isFinite(lon)&&Math.abs(lat)<=90&&Math.abs(lon)<=180;
}

// Only surface GPS trackers explicitly linked to the signed-in person's account.
// The caller chooses a source. Never infer the user's position from Home or other users.
function personalLocations(hass){
  const id=hass.user?.id,states=hass.states||{};
  if(!id)return [];
  const locations=new Map();
  for(const [key,person] of Object.entries(states)){
    if(!key.startsWith("person.")||person.attributes?.user_id!==id)continue;
    const {device_trackers,source}=person.attributes;
    const ids=new Set(Array.isArray(device_trackers)?device_trackers:[]);
    if(source)ids.add(source);
    for(const tracker of ids){
      if(typeof tracker!=="string"||!tracker.startsWith("device_tracker."))continue;
      const state=states[tracker],a=state?.attributes;
      if(!a||["unknown","unavailable"].includes(state.state)||a.canada_transit_vehicle||
         a.source_type!=="gps"||!validPoint(a.latitude,a.longitude))continue;
      const updated=Date.parse(state.last_updated);
      const stamp=Number.isFinite(updated)?new Date(updated).toLocaleString(undefined,
        {month:"short",day:"numeric",hour:"2-digit",minute:"2-digit"}):"time unknown";
      locations.set(tracker,{tracker,name:a.friendly_name||tracker,stamp,
        latitude:a.latitude,longitude:a.longitude,accuracy:a.gps_accuracy});
    }
  }
  return [...locations.values()];
}

export class Finder{
  constructor(host,hass,track){
    this.host=host;
    this.hass=hass;
    this.track=track;
    const style=document.createElement("link");
    style.rel="stylesheet";
    style.href=new URL("./finder.css?v=0.16.3",import.meta.url).href;
    this.view=node("div","wrap");
    const leaflet=node("link");
    leaflet.rel="stylesheet";
    leaflet.href=new URL("./leaflet.css",import.meta.url).href;
    host.replaceChildren(leaflet,style,this.view);
  }
  clearLocation(){
    this.geo=null;
    clearTimeout(this.locateTimer);
    this.pinMap?.remove();
    this.pinMap=null;
  }
  stop(){
    this.clearLocation();
    this.locationMessage="";
    this.session=null;
    this.ticket=null;
    clearTimeout(this.timer);
    this.near=null;
    this.view.replaceChildren();
  }
  async start(){
    this.stop();
    const token=this.session={};
    this.view.append(node("p","note","Loading Winnipeg routes and stops…"));
    try{
      const data=await this.hass().callApi("GET","canada_transit/find");
      if(token!==this.session)return;
      if(data.error)throw new Error(data.error);
      this.data=data;
      this.favorites=new Set(data.favorites);
      this.routes=new Map();
      this.served=new Map();
      for(const r of data.routes.sort((a,b)=>order(a.label,b.label))){
        this.routes.set(r.id,r);
        r.all=[...new Set(r.paths.flatMap(p=>p.stops))];
        for(const id of r.all){
          if(!this.served.has(id))this.served.set(id,[]);
          this.served.get(id).push(r.id);
        }
      }
      this.choose("route");
    }catch(err){
      if(token===this.session)this.view.replaceChildren(node("p","note",err.message||"Could not load the timetable."),button("Try again",()=>this.start()));
    }
  }
  choose(mode){
    this.mode=mode;
    this.route=null;
    this.path="";
    this.routeQuery=this.stopQuery="";
    this.clearLocation();
    this.near=null;
    this.locationMessage="";
    if(mode==="location")this.locate();
    else this.list();
  }
  reset(){
    clearTimeout(this.timer);
    this.ticket=null;
    this.host.scrollTop=0;
    this.view.replaceChildren();
    this.notice=node("div","notice");
    this.notice.setAttribute("role","status");
    this.view.append(this.notice);
  }
  list(scroll=0){
    this.reset();
    const byLocation=this.mode==="location";
    const modes=node("div","modes");
    for(const [id,name] of [["route","By Route"],["location","By Location"]]){
      const b=button(name,()=>this.choose(id));
      b.setAttribute("aria-pressed",String(this.mode===id));
      modes.append(b);
    }
    this.view.append(modes);
    if(this.data.warning)this.view.append(node("p","note",this.data.warning));
    if(this.route){
      const r=this.route;
      this.view.append(button("‹  All routes",()=>{this.route=null;this.list(this.routeScroll)},"back"));
      const title=node("h2","line");
      title.append(badge(r),node("span","",r.name));
      const select=node("select");
      select.setAttribute("aria-label","Direction and branch");
      select.add(new Option("All directions and branches · "+r.all.length+" stops",""));
      r.paths.forEach((p,i)=>{
        const from=this.data.stops[p.stops[0]][0];
        select.add(new Option((i+1)+". To "+(p.head||this.data.stops[p.stops.at(-1)][0])+" · "+p.stops.length+" stops · From "+from,String(i)));
      });
      select.value=this.path;
      select.onchange=()=>{this.path=select.value;this.stopQuery="";this.list()};
      this.view.append(title,select);
    }else if(byLocation){
      const line=node("div","line");
      line.append(node("h2","","Nearby stops"),button("Locate again",()=>this.locate(),"secondary"));
      this.view.append(line,node("div","note",this.locationMessage));
      this.locationOptions();
    }
    const showRoutes=!byLocation&&!this.route;
    const search=node("input");
    search.type="search";
    search.placeholder=showRoutes?"Search by route number or name":"Search by stop number or street";
    search.setAttribute("aria-label",search.placeholder);
    search.value=showRoutes?this.routeQuery:this.stopQuery;
    const results=node("div",showRoutes?"routes":"cards"),count=node("div","count");
    this.view.append(search,count,results);
    const render=()=>{
      results.replaceChildren();
      const q=search.value;
      if(showRoutes){
        this.routeQuery=q;
        for(const r of this.routes.values()){
          if(!matches(q,r.label,r.name))continue;
          const b=button("",()=>{
            this.routeScroll=this.host.scrollTop;
            this.route=r;this.path="";this.stopQuery="";
            this.list();
          },"line route");
          b.append(badge(r),node("span","grow",r.name),node("span","arrow","›"));
          results.append(b);
        }
        count.textContent=results.childElementCount+" routes";
      }else{
        this.stopQuery=q;
        let stops;
        if(this.route){
          const ids=this.path===""?this.route.all:this.route.paths[Number(this.path)].stops;
          stops=ids.map((id,i)=>({id,index:this.path===""?null:i+1}));
        }else if(this.near)stops=this.near;
        else if(q.trim())stops=Array.from(this.served.keys(),id=>({id}));
        else {count.textContent="";return}
        const filtered=stops.filter(s=>matches(q,s.id,this.data.stops[s.id][0]));
        const fallback=byLocation&&!this.near;
        count.textContent=filtered.length+" stops"+(fallback?" · Citywide search":byLocation?" within 1 km · Nearest first":this.path!==""?" · In travel order":" · All branches");
        let done=0;
        const more=button("More stops",()=>{
          more.remove();
          for(const s of filtered.slice(done,done+100))results.append(this.card(s));
          done+=100;
          if(done<filtered.length)results.append(more);
        },"secondary");
        more.click();
        if(!filtered.length)results.append(node("p","note",q?"No stops match your search.":this.route?"No stops listed for this route.":"No stops found within 1 km."));
      }
    };
    search.oninput=render;
    render();
    this.host.scrollTop=scroll;
  }
  locationOptions(){
    const box=node("div","sources");
    const locations=personalLocations(this.hass());
    for(const {name,tracker,stamp} of locations){
      const b=button("Use "+name,()=>{
        // Re-check ownership and availability in case the state changed after render.
        const fresh=personalLocations(this.hass()).find(s=>s.tracker===tracker);
        if(!fresh){
          this.clearLocation();
          this.near=null;
          this.locationMessage="That tracker is unavailable. Pick a point on the map.";
          this.list();
          return;
        }
        this.showNearby(fresh,"Last known location · "+fresh.name+" · Updated "+fresh.stamp);
      },"secondary");
      b.append(node("small","","Last known location · Updated "+stamp));
      box.append(b);
    }
    if(!locations.length&&!this.near&&!this.geo){
      box.append(node("div","note","No linked GPS location available. You can link your phone under Settings → People or pick a point below."));
    }
    box.append(button("Pick on map",()=>this.pickOnMap(),"secondary"));
    if(this.near||this.geo){
      const details=node("details");
      details.append(node("summary","","Other location options"),box);
      this.view.append(details);
    }else this.view.append(box);
  }
  pickOnMap(){
    this.clearLocation();
    this.reset();
    const canvas=node("div","pin-map");
    canvas.setAttribute("aria-label","Winnipeg street map");
    const cancel=button("‹  Back to nearby stops",()=>{
      this.clearLocation();
      if(!this.near)this.locationMessage="Choose a location or search citywide.";
      this.list();
    },"back");
    const confirm=button("Show stops within 1 km",()=>{
      const {lat,lng}=this.pinMap.getCenter();
      this.showNearby({latitude:lat,longitude:lng},"Selected map point · Straight-line distance");
    },"confirm");
    this.view.append(cancel,node("h2","","Pick a location"),
      node("p","note","Tap a street or move the map until the centre dot is where you want to search."),canvas,confirm);
    const map=this.pinMap=L.map(canvas,{minZoom:10,maxZoom:18,maxBounds:[[49.65,-97.55],[50.15,-96.75]],
      zoomAnimation:false,attributionControl:true}).setView([49.895,-97.14],12);
    localMap(map);
    const area=L.circle(map.getCenter(),{radius:1000,color:"#075e9c",weight:2,interactive:false}).addTo(map);
    const dot=L.circleMarker(map.getCenter(),{radius:7,color:"white",weight:3,fillColor:"#075e9c",
      fillOpacity:1,interactive:false}).addTo(map);
    map.on("move",()=>{area.setLatLng(map.getCenter());dot.setLatLng(map.getCenter())});
    map.on("click",e=>map.panTo(e.latlng,{animate:false}));
    requestAnimationFrame(()=>{if(this.pinMap===map)map.invalidateSize()});
  }
  showNearby({latitude,longitude,accuracy},source){
    this.clearLocation();
    this.stopQuery="";
    const near=[];
    for(const id of this.served.keys()){
      const [,y,x]=this.data.stops[id],distance=metres(latitude,longitude,y,x);
      if(distance<=1000)near.push({id,distance});
    }
    this.near=near.sort((a,b)=>a.distance-b.distance);
    this.locationMessage=source+(Number.isFinite(accuracy)&&accuracy>0?" · Accuracy about "+Math.round(accuracy)+" m":"");
    this.list();
  }
  locate(){
    this.clearLocation();
    const token=this.geo={};
    this.near=null;
    this.stopQuery="";
    const fail=message=>{
      if(this.geo!==token)return;
      this.clearLocation();
      this.locationMessage=message+" Choose a location below or search citywide.";
      this.list();
    };
    if(!window.isSecureContext){
      fail(location.protocol==="http:"?"This screen is using HTTP. Direct GPS needs HTTPS.":
        "Direct GPS is unavailable in this connection.");
      return;
    }
    if(!navigator.geolocation?.getCurrentPosition){
      fail("This app view does not provide browser location.");return;
    }
    this.locationMessage="Finding your location on this device…";
    this.list();
    this.locateTimer=setTimeout(()=>fail("Location timed out."),17000);
    try{
      navigator.geolocation.getCurrentPosition(({coords})=>{
        if(this.geo!==token)return;
        if(!validPoint(coords?.latitude,coords?.longitude)){fail("No valid GPS coordinates received.");return}
        this.showNearby(coords,"This device · Straight-line distance");
      },err=>fail(err.code===1?"Allow location in your browser or app settings, then tap Locate again.":
        err.code===3?"Location timed out.":"Couldn’t get your location. Check GPS and try again."),
      {enableHighAccuracy:true,timeout:15000,maximumAge:30000});
    }catch{fail("This app view could not start browser location.")}
  }
  heart(id){
    const el=button("",async()=>{
      const token=this.session;
      el.disabled=true;
      try{
        const response=await this.hass().callApi("POST","canada_transit/stops",
          {action:this.favorites.has(id)?"remove":"add",stop:id,ids_only:true});
        if(this.session!==token)return;
        if(!response.favorites)throw new Error(response.error||"Could not update My stops.");
        this.favorites=new Set(response.favorites);
        for(const b of this.view.querySelectorAll(".heart"))if(b.dataset.id===id)b.replaceWith(this.heart(id));
        this.notice.textContent="";
      }catch(err){
        if(this.session===token)this.notice.textContent=err.message||"Could not update My stops.";
      }finally{el.disabled=false}
    },"heart");
    const saved=this.favorites.has(id);
    el.dataset.id=id;
    el.textContent=saved?"♥":"♡";
    el.setAttribute("aria-pressed",String(saved));
    el.setAttribute("aria-label",(saved?"Remove stop "+id+" from":"Add stop "+id+" to")+" My stops");
    return el;
  }
  card({id,index,distance}){
    const card=node("div","stop");
    const open=()=>{
      this.clearLocation();
      this.scroll=this.host.scrollTop;
      this.id=id;
      this.filter="";
      this.schedule();
    };
    const b=button("",open,"open");
    const line=node("div","line");
    if(index)line.append(node("span","index",index));
    line.append(node("strong","","Stop "+id));
    if(distance!=null)line.append(node("span","distance",Math.round(distance)+" m away"));
    const foot=node("div","line");
    const badges=node("div","badges grow");
    for(const rid of this.served.get(id))badges.append(badge(this.routes.get(rid)));
    foot.append(badges,node("span","action","View schedule ›"));
    b.append(line,node("div","street",this.data.stops[id][0]),foot);
    card.append(b,this.heart(id));
    return card;
  }
  async schedule(day="",refresh=false){
    const oldScroll=refresh?this.host.scrollTop:0;
    clearTimeout(this.timer);
    if(!refresh){
      this.reset();
      this.view.append(button("‹  Back to stops",()=>this.list(this.scroll),"back"),node("p","note","Loading departures…"));
    }
    const ticket=this.ticket={};
    const id=this.id;
    try{
      const response=await this.hass().callApi("GET","canada_transit/find?stop="+encodeURIComponent(id)+(day?"&date="+encodeURIComponent(day):""));
      if(this.ticket!==ticket)return;
      if(!response.rows)throw new Error(response.error||"Schedule unavailable.");
      this.drawBoard(response,day);
      this.host.scrollTop=oldScroll;
    }catch(err){
      if(this.ticket!==ticket)return;
      this.view.replaceChildren(button("‹  Back to stops",()=>this.list(this.scroll),"back"),node("p","note",err.message||"Schedule unavailable."),button("Retry",()=>this.schedule(day)));
    }
    if(!day){
      const next=()=>{
        if(this.ticket!==ticket)return;
        if(document.hidden)this.timer=setTimeout(next,15000);
        else this.schedule("",true);
      };
      this.timer=setTimeout(next,120000);
    }
  }
  drawBoard(data,day){
    const id=this.id;
    const title=node("div","line");
    title.append(node("h2","grow","Stop "+id),this.heart(id));
    const modes=node("div","modes");
    for(const [name,d] of [["Next 2 hours",""],["Full day",day||data.today]]){
      const b=button(name,()=>this.schedule(d));
      b.setAttribute("aria-pressed",String(!!day===!!d));
      modes.append(b);
    }
    this.view.replaceChildren(this.notice,button("‹  Back to stops",()=>this.list(this.scroll),"back"),title,
      node("div","street",this.data.stops[id][0]),modes);
    if(day){
      const date=node("input");
      date.type="date";
      date.setAttribute("aria-label","Schedule date in Winnipeg");
      date.value=day;
      date.onchange=()=>{if(date.value)this.schedule(date.value)};
      this.view.append(date,node("p","note","Published timetable · Winnipeg time"));
    }else{
      this.view.append(node("p","note","Winnipeg time · "+time(data.now)+" · Checks every 2 min. Times are scheduled unless marked as estimates."));
    }
    if(data.warning)this.view.append(node("p","warning",data.warning));
    const filters=node("div","filters"),rows=node("div","departures");
    const options=[...new Set([...(this.served.get(id)||[]),...data.rows.map(r=>String(r.route))])].sort(order);
    if(!options.includes(this.filter))this.filter="";
    const render=()=>{
      filters.replaceChildren();
      rows.replaceChildren();
      for(const rid of ["",...options]){
        const b=button(this.routes.get(rid)?.label||rid||"All routes",()=>{this.filter=rid;render()});
        b.setAttribute("aria-pressed",String(this.filter===rid));
        filters.append(b);
      }
      for(const r of data.rows){
        const rid=String(r.route);
        if(this.filter&&rid!==this.filter)continue;
        const route=this.routes.get(rid);
        const canTrack=!day&&this.data.fleet;
        const el=canTrack?button("",()=>this.track({...r,stop:id,due_local:time(r.due)}),"departure"):node("div","departure");
        const info=node("div","grow");
        info.append(node("strong","",r.head||route?.name||"Route "+rid));
        const diff=r.delay_seconds;
        const detail=[];
        if(diff!=null)detail.push(diff===0?"Estimate matches schedule":"Est. "+(Math.abs(diff)<60?Math.abs(diff)+" s":+(Math.abs(diff)/60).toFixed(1)+" min")+(diff>0?" late":" early")+" · Scheduled "+time(r.scheduled));
        if(r.bus)detail.push("Bus "+r.bus);
        if(r.run)detail.push("Run "+r.run);
        if(detail.length)info.append(node("div","meta",detail.join(" · ")));
        const when=node("div","when",time(r.due));
        if(!day){
          const wait=Math.ceil((Date.parse(r.due)-Date.parse(data.now))/60000);
          when.append(node("div","meta",wait<=0?"Due":wait+" min"));
        }
        el.append(badge(route,rid),info,when);
        if(canTrack){
          el.title="View on Estimates map";
          el.append(node("span","arrow","›"));
        }
        rows.append(el);
      }
      if(!rows.childElementCount)rows.append(node("p","note",day?"No scheduled departures for this selection.":"No departures in the next two hours. Try Full day."));
    };
    render();
    this.view.append(filters,rows);
  }
}
