import {Finder} from "./map/finder.js?v=0.16.3";
import {Estimates,historyLabel} from "./map/estimates.js?v=0.16.3";
const build="0.16.3";
const panelName="canada-transit-panel-v"+build.replaceAll(".","-");
class CanadaTransitPanel extends HTMLElement {
  constructor() {
    super();
    const root = this.attachShadow({mode:"open"});
    root.innerHTML = `<style>
    :host{display:flex;height:100vh;height:100dvh;min-height:430px;flex-direction:column;background:var(--primary-background-color);color:var(--primary-text-color);font:15px system-ui}
    header,nav{display:flex;align-items:center;gap:8px;padding:10px 16px;flex-wrap:wrap}
    @media(max-width:680px){nav{flex-wrap:nowrap;overflow-x:auto;white-space:nowrap;flex-shrink:0;padding:7px 10px}}
    header{background:#113957;color:white;font-size:19px;font-weight:600}
    button,input,a{font:inherit;border:none;padding:9px;border-radius:7px;color:inherit}
    button{cursor:pointer;background:var(--secondary-background-color)}
    button.active{background:#006e68;color:white}
    header button{background:transparent}header a{margin-left:auto;font-size:14px}
    main{overflow:auto;padding:0 16px 24px}iframe{flex:1;width:100%;border:none}
    input{background:var(--card-background-color);width:min(90%,360px)}
    article{padding:14px;background:var(--card-background-color);margin:10px 0;border-radius:10px;border-left:4px solid #149b92;line-height:1.65}
    article{cursor:pointer}
    article .track{float:right;background:#006e68;color:white;margin:0 0 6px 10px}
    .alerts{border:1px solid #808e995c;border-radius:10px;padding:12px 14px;margin:10px 0 16px;line-height:1.5;background:var(--card-background-color,#fff)}
    .alerts select{background:var(--card-background-color,#fff);color:inherit;border:1px solid #8899a9;border-radius:6px;font:inherit;padding:6px;max-width:100%}
    .alerts .picker,.alerts .item{display:flex;flex-wrap:wrap;gap:8px;align-items:center;justify-content:space-between}
    .alerts .item{border-top:1px solid #808e994d;margin-top:9px;padding-top:9px}
    .alerts .item span{flex:1;min-width:160px}
    .alerts small{display:block;margin-top:6px}
    .alerts button,.remind{background:var(--secondary-background-color,#e5f3ef);border:1px solid #558f83}
    .remind{display:block;clear:both;margin-top:9px;padding:7px 12px;font-weight:600;font-size:14px}
    .alerts .notice{font-weight:600}
    details.learning{margin:0 0 15px;max-width:700px;font-size:14px;line-height:1.5}
    details.learning summary{cursor:pointer;font-weight:600}
    .historical{font-size:14px;padding:6px 10px;margin-top:6px;border-left:3px solid #9071ca;background:#9071ca16}
    article:after{content:"";display:block;clear:both}
    article a{color:var(--primary-color);display:inline-block;padding:0}
    </style><header><button aria-label="Menu">☰</button>Winnipeg Transit <small style="font-size:12px;font-weight:400">v${build}</small><a target="_blank" rel="noopener noreferrer" hidden>Open WTLive ↗</a></header>
    <nav></nav><div id="finder" hidden></div><div id="estimates" hidden></div><div id="fleet" style="overflow:auto" hidden></div><main><p>Configured stops · Scheduled movements, Winnipeg time. Garage refers to the run.</p>
    <button type="button" class="browse" style="background:#075e9c;color:white;margin-bottom:12px">Browse routes and nearby stops ›</button>
    <form><input aria-label="Stop number" inputmode="numeric" pattern="[0-9]{5}" maxlength="5" required placeholder="Stop number, e.g. 10641">
    <button type="submit" style="background:#006e68;color:white">Add stop</button></form>
    <p role="status"></p><div class="saved" style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px"></div>
    <div class="alerts" hidden>
      <div class="picker"><strong>5-minute alerts</strong><select aria-label="Notify my phone"></select></div>
      <small class="hint"></small><div class="notice" aria-live="polite"></div><div class="watches"></div>
    </div>
    <details class="learning" hidden><summary></summary>
    Local history uses Winnipeg Transit estimates collected near stops. It takes at least five similar trips across two earlier service days to make a prediction. “API + history” uses travel times from an earlier stop on the same trip. Alerts always use Winnipeg Transit estimates.
    </details>
    <input class="search" placeholder="Search bus, run, route, garage or stop"><section></section></main>
    <iframe title="WTLive" referrerpolicy="no-referrer" hidden></iframe>`;
    root.querySelector("button").onclick=()=>this.dispatchEvent(new CustomEvent("hass-toggle-menu",{bubbles:true,composed:true}));
    root.querySelector("main .search").oninput=()=>this.render();
    const form=root.querySelector("form");
    form.onsubmit=event=>{
      event.preventDefault();
      this.loadStops({action:"add",stop:form.querySelector("input").value.trim()});
    };
    const frame=root.querySelector("iframe"), link=root.querySelector("a");
    for(const [name,path] of Object.entries({"My stops":"","Find a stop":"find","Estimates":"est","GPS map":"local","WTLive map":"tracker/routes/map/?Route=AllC","Bus tracker":"tracker/","Timetables":"timetables/","History":"history/"})){
      const btn=document.createElement("button");
      btn.textContent=name;
      if(path==="est")this.mapTab=btn;
      if(path==="find")root.querySelector("main .browse").onclick=()=>{
        btn.scrollIntoView({block:"nearest",inline:"nearest"});
        btn.click();
      };
      btn.classList.toggle("active",!path);
      btn.onclick=()=>{
        root.querySelector("nav .active").classList.remove("active");
        btn.classList.add("active");
        root.querySelector("main").hidden=!!path;
        this.local=path==="local";
        root.querySelector("#fleet").hidden=!this.local;
        frame.hidden=link.hidden=!path||this.local;
        const estimates=root.querySelector("#estimates");
        estimates.hidden=path!=="est";
        this.estimates?.stop();
        const finder=root.querySelector("#finder");
        finder.hidden=path!=="find";
        this.finder?.stop();
        if(path==="find"){
          frame.hidden=link.hidden=true;
          frame.src="about:blank";
          this.finder??=new Finder(finder,()=>this.currentHass,row=>{
            this.departure=row;
            this.mapTab.click();
          });
          this.finder.start();
          return;
        }
        if(path==="est"){
          frame.hidden=link.hidden=true;
          frame.src="about:blank";
          this.estimates??=new Estimates(estimates,()=>this.currentHass);
          this.estimates.start(this.departure);
          this.departure=null;
          return;
        }
        if(this.local){
          frame.src="about:blank";
          this.showFleet();
          return;
        }
        frame.src=path ? link.href="https://www.wtlivewpg.com/php/"+path : "about:blank";
        if(!path){this.render();this.loadStops();this.loadAlerts()}
      };
      root.querySelector("nav").append(btn);
    }
  }
  async loadStops(change=null){
    const root=this.shadowRoot;
    if(!this.currentHass||this.loadingStops||document.hidden||root.querySelector("main").hidden)return;
    this.loadingStops=true;
    const msg=root.querySelector('main [role="status"]');
    const form=root.querySelector("form");
    form.querySelector("button").disabled=true;
    try{
      const result=await this.currentHass.callApi(change?"POST":"GET","canada_transit/stops",change||undefined);
      if(result.error){msg.textContent=result.error;return}
      this.items=result.items||[];
      const learning=root.querySelector(".learning");
      learning.hidden=!result.history||!!result.denied;
      if(result.history)learning.querySelector("summary").textContent=result.history.unavailable?"Local history unavailable":
        "Local travel history · "+result.history.samples.toLocaleString()+" stop samples saved";
      this.denied=!!result.denied;
      form.hidden=this.denied;
      root.querySelector("main .search").hidden=this.denied;
      msg.textContent=result.denied?"Ask an administrator to add you to Transit viewers in the Winnipeg estimated fleet settings.":"Personal stops refresh every two minutes while this tab is open.";
      if(change?.action==="add")form.reset();
      const saved=root.querySelector(".saved");
      saved.replaceChildren();
      for(const item of this.items){
        const b=document.createElement("button");
        b.textContent=item.stop+(item.error?" · "+item.error:"")+" ×";
        b.setAttribute("aria-label","Remove stop "+item.stop);
        b.onclick=()=>this.loadStops({action:"remove",stop:item.stop});
        saved.append(b);
      }
      this.render();
    }catch{msg.textContent="Could not load personal stops. Check your access and reload."}
    finally{this.loadingStops=false;form.querySelector("button").disabled=false}
  }
  async loadAlerts(change=null){
    const root=this.shadowRoot;
    if(!this.currentHass||this.savingAlert||(!change&&(document.hidden||root.querySelector("main").hidden)))return;
    const box=root.querySelector(".alerts"),notice=box.querySelector(".notice");
    const ticket=this.alertRequest={};
    if(change){this.savingAlert=true;notice.textContent="Updating alert…"}
    try{
      const result=await this.currentHass.callApi(change?"POST":"GET","canada_transit/alerts",change||undefined);
      if(ticket!==this.alertRequest||!Array.isArray(result.phones))return;
      box.hidden=false;
      const select=box.querySelector("select");
      const previous=select.value;
      if(JSON.stringify(this.phones)!==JSON.stringify(result.phones)){
        this.phones=result.phones;
        select.replaceChildren(...this.phones.map(p=>new Option(p.name,p.id)));
        if(this.phones.some(p=>p.id===previous))select.value=previous;
      }
      select.hidden=!this.phones.length;
      box.querySelector(".hint").textContent=this.phones.length?
        "One notification per departure, even with the map closed. Requires an arrival or departure estimate. Active stops share the API budget.":
        "Sign in to the Home Assistant Companion App on your phone with this account and enable notifications. Each phone needs a unique device name.";
      if(change||this.alertFailed)notice.textContent=result.error||(change?.action==="add"?"Alert set.":change?"Alert removed.":"");
      this.alertFailed=false;
      this.alerts=result.alerts||[];
      const list=box.querySelector(".watches");
      list.replaceChildren();
      for(const item of this.alerts){
        const div=document.createElement("div"),text=document.createElement("span"),remove=document.createElement("button");
        div.className="item";
        text.textContent=item.route+" · Stop "+item.stop+" · "+item.time+" · "+item.device+" · "+item.status;
        remove.textContent=item.active?"Cancel alert":"Dismiss";
        remove.onclick=()=>this.loadAlerts({action:"remove",id:item.id});
        div.append(text,remove);list.append(div);
      }
      this.render();
    }catch(err){
      if(ticket!==this.alertRequest)return;
      box.hidden=err?.status_code===403;
      this.alertFailed=true;
      notice.textContent="Could not update phone alerts. Check viewer access and reload.";
    }finally{if(change)this.savingAlert=false}
  }
  disconnectedCallback(){this.finder?.stop();this.estimates?.stop();clearInterval(this.stopTimer);clearInterval(this.alertTimer)}
  connectedCallback(){
    this.stopTimer=setInterval(()=>this.loadStops(),120000);
    this.alertTimer=setInterval(()=>this.loadAlerts(),30000);
    this.loadStops();this.loadAlerts();
    if(!this.shadowRoot.querySelector("#finder").hidden)this.finder?.start();
    if(!this.shadowRoot.querySelector("#estimates").hidden)this.estimates?.start();
  }
  set hass(hass){
    const first=!this.currentHass;
    this.currentHass=hass;
    if(first&&this.isConnected){this.loadStops();this.loadAlerts()}
    if(this.states===hass.states)return;
    this.states=hass.states;
    if(this.local)this.showFleet();
    this.render();
  }
  async showFleet(){
    const holder=this.shadowRoot.querySelector("#fleet");
    const ids=Object.values(this.states||{}).filter(s=>
      s.entity_id.startsWith("device_tracker.") && s.attributes.canada_transit_vehicle &&
      s.state!=="unavailable" && Number.isFinite(s.attributes.latitude) &&
      Number.isFinite(s.attributes.longitude)).map(s=>s.entity_id).sort();
    const key=JSON.stringify(ids);
    const estimates=this.shadowRoot.querySelector("#estimates");
    if(!ids.length){
      this.fleetKey=key;
      this.mapCard=null;
      holder.style.padding="6px 14px";
      holder.textContent="Showing Winnipeg estimates. No GPS feed is reporting positions. These locations use schedules and stop timing.";
      if(estimates.hidden){
        estimates.hidden=false;
        this.estimates??=new Estimates(estimates,()=>this.currentHass);
        this.estimates.start();
      }
      return;
    }
    estimates.hidden=true;
    this.estimates?.stop();
    holder.style.padding="";
    if(this.fleetKey===key){
      if(this.mapCard)this.mapCard.hass=this.currentHass;
      return;
    }
    this.fleetKey=key;
    this.mapCard=null;
    holder.textContent=ids.length+" reported GPS vehicles";
    try{
      const helpers=await window.loadCardHelpers();
      if(key!==this.fleetKey)return;
      const card=helpers.createCardElement({type:"map",entities:ids,auto_fit:true,hours_to_show:0,aspect_ratio:"80%"});
      card.hass=this.currentHass;
      this.mapCard=card;
      holder.append(card);
    }catch{
      holder.textContent="Map unavailable here. Add the bus trackers to a Home Assistant dashboard Map card.";
      this.fleetKey=null;
    }
  }
  render(){
    const root=this.shadowRoot;
    if(root.querySelector("main").hidden)return;
    const q=root.querySelector("main .search").value.trim().toLowerCase();
    const section=root.querySelector("main section");
    if(this.denied){
      this.last=null;
      section.replaceChildren();
      return;
    }
    const rows=[];
    for(const state of Object.values(this.states||{})){
      const a=state.attributes;
      if(!a.winnipeg_stop||state.state==="unavailable")continue;
      for(const d of a.departures||[])rows.push({...d,stop:a.winnipeg_stop});
    }
    const seen=new Set(rows.map(r=>[r.stop,r.route,r.scheduled,r.trip].join("/")));
    for(const item of this.items||[]){
      for(const d of item.departures||[]){
        if(!seen.has([item.stop,d.route,d.scheduled,d.trip].join("/")))rows.push({...d,stop:item.stop});
      }
    }
    const key=JSON.stringify([q,rows,this.phones,this.alerts?.map(a=>[a.id,a.active])]);
    if(key===this.last)return;
    this.last=key;
    section.replaceChildren();
    for(const d of rows.sort((a,b)=>Date.parse(a.due)-Date.parse(b.due))){
      if(!Object.values(d).join(" ").toLowerCase().includes(q))continue;
      const card=document.createElement("article");
      const add=(tag,value)=>{const el=document.createElement(tag);el.textContent=value;card.append(el);return el};
      const time=d.due_local||new Date(d.due).toLocaleTimeString("en-CA",{timeZone:"America/Winnipeg",hour:"2-digit",minute:"2-digit",hour12:false});
      const s=d.delay_seconds;
      const delay=s==null?"schedule only":s===0?"estimate matches schedule":Math.abs(s)+" s "+(s>0?"late":"early");
      const track=add("button","View on map →");
      track.className="track";
      track.setAttribute("aria-label","Track "+(d.bus?"bus "+d.bus:"route "+d.route)+" at stop "+d.stop+" · "+time);
      card.onclick=event=>{
        if(event.target.closest("a,.remind"))return;
        this.departure={...d};
        this.mapTab.click();
      };
      add("strong",time+" · "+d.route+" · Bus "+(d.bus??"—")+" · "+delay);
      if(d.history)add("div",historyLabel(d.history)).className="historical";
      add("div","Stop "+d.stop+" · Run "+(d.run||"—")+" · "+(d.scheduled_garage||d.garage||"Garage unknown"));
      if(this.phones?.length){
        const alert=this.alerts.find(a=>String(a.stop)===String(d.stop)&&String(a.route)===String(d.route)&&
          a.scheduled===d.scheduled&&String(a.trip)===String(d.trip??null));
        const button=add("button",alert?(alert.active?"Cancel alert":alert.status):"Alert me 5 min before");
        button.className="remind";
        button.disabled=!!alert&&!alert.active;
        button.onclick=()=>this.loadAlerts(alert?{action:"remove",id:alert.id}:{
          action:"add",device:root.querySelector(".alerts select").value,
          stop:d.stop,route:d.route,trip:d.trip??null,scheduled:d.scheduled
        });
      }
      for(const [k,label] of [["pull_out","Out"],["pull_in","In"]]){
        if(d[k])add("div",label+" "+d[k]+" "+(d[k+"_route"]||(d.card_page?" · Route unspecified":"")));
        }
        if(d.card_page){
          if(d.return_trip_note)add("div","Return trip · "+d.return_trip_note);
          add("div","Local PDF · "+d.service+" p. "+d.card_page+(d.card_review?" · "+d.card_review:""));
      }
      if(d.timetable?.startsWith("https://www.wtlivewpg.com/php/timetables/")){
        const link=add("a",d.service+" run & notes on WTLive ↗");
        link.href=d.timetable;link.target="_blank";link.rel="noopener noreferrer";
      }
      section.append(card);
    }
    if(!section.childElementCount)section.textContent="No matching departures. Check your configured Winnipeg stops.";
  }
}
if(!customElements.get(panelName))customElements.define(panelName,CanadaTransitPanel);
