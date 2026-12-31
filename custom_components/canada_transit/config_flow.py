import voluptuous as vol
from homeassistant import config_entries
from homeassistant.helpers import selector
from . import DOMAIN, fetch, ids
from .budget import DEFAULTS, Paused
from homeassistant.core import callback


class TransitFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1
    MINOR_VERSION = 2

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return BudgetOptions()


    async def async_step_user(self, user_input=None):
        if user_input:
            self.transit_source = user_input["source"]
            return await self.async_step_details()
        return self.async_show_form(step_id="user", data_schema=vol.Schema({
            vol.Required("source", default="winnipeg_fleet"): vol.In(["winnipeg_fleet", "winnipeg", "calgary", "gtfs"])
        }))

    async def async_step_details(self, user_input=None):
        fields = {}
        if self.transit_source.startswith("winnipeg"):
            if self.transit_source == "winnipeg":
                fields[vol.Required("stop")] = str
            fields[vol.Required("api_key")] = selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD))
            if self.transit_source == "winnipeg":
                fields[vol.Optional("route")] = str
        else:
            if self.transit_source == "gtfs":
                fields[vol.Required("agency")] = str
                fields[vol.Required("positions")] = str
            fields[vol.Required("vehicles")] = str
            fields[vol.Optional("updates")] = str
        if self.transit_source!="winnipeg_fleet":
            fields[vol.Required("interval", default=120 if self.transit_source=="winnipeg" else 60)] = selector.NumberSelector(
                selector.NumberSelectorConfig(min=30, max=86400, mode=selector.NumberSelectorMode.BOX))
        errors = {}
        if user_input:
            cfg = {k: v.strip() if isinstance(v, str) else v for k, v in user_input.items()}
            cfg["source"] = self.transit_source
            if self.transit_source == "winnipeg_fleet":
                valid = bool(cfg["api_key"])
                title = "Winnipeg estimated fleet"
            elif self.transit_source == "winnipeg":
                valid = cfg["stop"].isdigit() and cfg["api_key"]
                title = f"Winnipeg {cfg['stop']} {cfg.get('route', '')}".strip()
            else:
                agency = cfg.get("agency", "calgary")
                valid = (agency and ("*" not in ids(cfg) or ids(cfg) == {"*"}) and 0 < len(ids(cfg)) <= 50
                         and all(cfg[k].startswith("https://") for k in ("positions", "updates") if k in cfg))
                title = f"{agency} {', '.join(sorted(ids(cfg)))}"
            if not valid:
                errors["base"] = "invalid"
            else:
                await self.async_set_unique_id(title)
                self._abort_if_unique_id_configured()
                try:
                    probe = dict(cfg, source="winnipeg", stop="10641") if self.transit_source == "winnipeg_fleet" else cfg
                    await fetch(self.hass, probe)
                except Paused:
                    errors["base"] = "paused"
                except Exception:
                    errors["base"] = "cannot_connect"
                else:
                    return self.async_create_entry(title=title, data=cfg)
        return self.async_show_form(step_id="details", data_schema=vol.Schema(fields), errors=errors)

class BudgetOptions(config_entries.OptionsFlow):
    async def async_step_init(self,user_input=None):
        if self.config_entry.data["source"]!="winnipeg_fleet":
            return self.async_abort(reason="fleet_only")
        users=[u for u in await self.hass.auth.async_get_users()
               if u.is_active and not u.is_admin and not u.system_generated]
        if user_input is not None:
            data={k:int(user_input[k]) for k in DEFAULTS}
            data["background"]=bool(user_input.get("background",False))
            data["viewers"]=[u.id for u in users if u.id in user_input.get("viewers",[])]
            return self.async_create_entry(title="",data=data)
        fields={vol.Required("background",default=self.config_entry.options.get("background",False)):bool}
        if users:
            chosen=[u.id for u in users if u.id in self.config_entry.options.get("viewers",[])]
            fields[vol.Optional("viewers",default=chosen)]=selector.SelectSelector(
                selector.SelectSelectorConfig(multiple=True,options=[
                    {"value":u.id,"label":(u.name or "User")+" ("+u.id[:6]+")"} for u in users]))
        for key,default in DEFAULTS.items():
            fields[vol.Required(key,default=self.config_entry.options.get(key,default))]=selector.NumberSelector(
                selector.NumberSelectorConfig(min=20 if key=="period" else 1,max={"batch":40,"minute":90,"period":86400}.get(key,129600),step=1,
                                              mode=selector.NumberSelectorMode.BOX))
        return self.async_show_form(step_id="init",data_schema=vol.Schema(fields))
