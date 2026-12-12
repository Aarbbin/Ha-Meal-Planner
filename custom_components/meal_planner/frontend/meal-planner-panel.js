/*
 * Meal Planner sidebar page: add, edit, import and delete recipes,
 * and see or change this week's meals.
 * Plain web component, no build step.
 */

const esc = (v) =>
  String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

const fmtQty = (q) => {
  if (q === null || q === undefined || q === "") return "";
  const n = Number(q);
  if (Number.isNaN(n)) return String(q);
  const whole = Math.floor(n);
  const frac = Math.round((n - whole) * 100) / 100;
  const map = { 0.25: "¼", 0.5: "½", 0.75: "¾", 0.33: "⅓", 0.67: "⅔" };
  if (frac && map[frac]) return (whole ? String(whole) : "") + map[frac];
  return String(Math.round(n * 100) / 100);
};

const ingredientLine = (i) =>
  [fmtQty(i.quantity), i.unit, i.name].filter((x) => x !== "" && x !== null && x !== undefined).join(" ") +
  (i.note ? ` (${i.note})` : "");


// Reload once when Home Assistant serves a newer copy of this file (after an update and restart),
// so nobody has to clear the app cache by hand.
const MP_LOADED_VERSION = new URL(import.meta.url).searchParams.get("v");
async function mpReloadIfUpdated(hass, key, tries = 12) {
  if (!MP_LOADED_VERSION || !hass?.callWS) return;
  let served;
  try {
    served = (await hass.callWS({ type: "meal_planner/frontend" }))[key];
  } catch (_e) {
    // Home Assistant may still be starting up after a restart: try again shortly.
    if (tries > 1) setTimeout(() => mpReloadIfUpdated(hass, key, tries - 1), 5000);
    return;
  }
  if (!served || served === MP_LOADED_VERSION) return;
  const flag = `meal_planner_reloaded_${key}_${served}`;
  if (sessionStorage.getItem(flag)) return; // never loop
  sessionStorage.setItem(flag, "1");
  location.reload();
}
function mpWatchForUpdates(hass, key) {
  if (!hass?.connection || hass.connection.__mpWatch?.[key]) return;
  hass.connection.__mpWatch = { ...(hass.connection.__mpWatch || {}), [key]: true };
  hass.connection.addEventListener("ready", () => mpReloadIfUpdated(hass, key)); // after a restart
  mpReloadIfUpdated(hass, key);
}

const EMPTY = {
  name: "", description: "", servings: "", prep_time: "", total_time: "", tags: [], image: "",
  meal_type: "dinner", ingredients: [], steps: [],
};

class MealPlannerPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._recipes = [];
    this._week = null;
    this._view = "list"; // list | edit | show
    this._current = null;
    this._search = "";
    this._busy = "";
    this._error = "";
    this._loaded = false;
    this._photos = []; // [{file, url}] waiting to be read as one recipe
    this._servings = "";
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (this._menu) {
      this._menu.hass = hass;
    }
    if (first) {
      mpWatchForUpdates(hass, "panel");
      this._render();
      this._load();
      this._subscribe();
    }
  }

  set narrow(v) {
    this._narrow = v;
    if (this._menu) this._menu.narrow = v;
  }

  set panel(_v) {}

  disconnectedCallback() {
    if (this._unsub) this._unsub.then((u) => u()).catch(() => {});
    this._unsub = null;
  }

  connectedCallback() {
    if (this._hass && !this._unsub) this._subscribe();
  }

  _subscribe() {
    // Reload when our sensors change.
    this._unsub = this._hass.connection
      .subscribeMessage(() => this._load(), {
        type: "subscribe_trigger",
        trigger: { platform: "state", entity_id: ["sensor.meal_plan", "sensor.meal_planner_recipes"] },
      })
      .catch(() => () => {});
  }

  async _ws(msg) {
    return this._hass.callWS(msg);
  }

  async _service(service, data, withResponse = false) {
    const res = await this._ws({
      type: "call_service",
      domain: "meal_planner",
      service,
      service_data: data,
      ...(withResponse ? { return_response: true } : {}),
    });
    return res?.response;
  }

  async _load() {
    try {
      const [recipes, week] = await Promise.all([
        this._ws({ type: "meal_planner/recipes" }),
        this._ws({ type: "meal_planner/week" }),
      ]);
      this._recipes = recipes.recipes || [];
      this._week = week;
      this._loaded = true;
      this._error = "";
    } catch (err) {
      this._error = err?.message || "Meal Planner is not set up yet. Add it in Settings > Devices & services.";
    }
    if (this._view === "list") this._render();
  }

  async _run(label, fn) {
    this._busy = label;
    this._error = "";
    this._render();
    try {
      await fn();
    } catch (err) {
      this._error = err?.message || String(err);
    }
    this._busy = "";
    this._render();
  }

  _inWeek(id) {
    return (this._week?.meals || []).some((m) => m.id === id);
  }

  // Actions

  _toggleWeek(id) {
    return this._run("", async () => {
      await this._service(this._inWeek(id) ? "remove_week_meal" : "add_week_meal", { recipe_id: id });
      await this._load();
    });
  }

  _delete(id) {
    const r = this._recipes.find((x) => x.id === id);
    if (!r || !confirm(`Delete "${r.name}"?`)) return;
    this._run("Deleting…", async () => {
      await this._service("delete_recipe", { recipe_id: id });
      this._view = "list";
      await this._load();
    });
  }

  _edit(recipe) {
    this._current = recipe ? { ...recipe } : { ...EMPTY };
    this._view = "edit";
    this._render();
  }

  _show(id) {
    this._current = this._recipes.find((r) => r.id === id);
    this._view = "show";
    this._render();
  }

  _save() {
    const f = this.shadowRoot.querySelector("form.recipe");
    const val = (n) => f.elements[n].value.trim();
    const num = (n) => (val(n) === "" ? null : Number(val(n)));
    const data = {
      name: val("name"),
      description: val("description"),
      servings: num("servings"),
      prep_time: num("prep_time"),
      total_time: num("total_time"),
      tags: val("tags").split(",").map((t) => t.trim()).filter(Boolean),
      image: val("image") || null,
      meal_type: val("meal_type"),
      ingredients: val("ingredients").split("\n").map((l) => l.trim()).filter(Boolean),
      steps: val("steps").split("\n").map((l) => l.trim()).filter(Boolean),
    };
    if (!data.name) {
      this._error = "Give the recipe a name.";
      this._render();
      return;
    }
    const addToWeek = f.elements.add_to_week?.checked;
    this._run("Saving…", async () => {
      let saved;
      if (this._current.id) {
        saved = (await this._service("update_recipe", { recipe_id: this._current.id, ...data }, true)).recipe;
        if (addToWeek && !this._inWeek(saved.id)) await this._service("add_week_meal", { recipe_id: saved.id });
      } else {
        saved = (await this._service("add_recipe", { ...data, add_to_week: !!addToWeek }, true)).recipe;
      }
      await this._load();
      this._current = saved;
      this._view = "show";
    });
  }

  _importUrl() {
    const input = this.shadowRoot.querySelector("#url");
    const url = input.value.trim();
    if (!url) return;
    this._run("Importing recipe from link…", async () => {
      const res = await this._service("import_from_url", { url }, true);
      await this._load();
      this._current = res.recipe;
      this._view = "edit"; // let them check it
    });
  }

  async _upload(file) {
    const body = new FormData();
    body.append("media_content_id", "media-source://media_source/local/.");
    body.append("file", file);
    const resp = await this._hass.fetchWithAuth("/api/media_source/local_source/upload", { method: "POST", body });
    if (!resp.ok) throw new Error(`Could not upload ${file.name} (${resp.status}). Is a local media folder set up?`);
    const { media_content_id } = await resp.json();
    return { media_content_id, media_content_type: file.type || "image/jpeg" };
  }

  _setPhoto(files) {
    if (!files?.length) return;
    const id = this._current.id;
    this._run("Saving photo…", async () => {
      const image = await this._upload(files[0]);
      const res = await this._service("set_recipe_image", { recipe_id: id, image }, true);
      await this._load();
      this._current = res.recipe;
    });
  }

  _toggleFavourite(id) {
    const r = this._recipes.find((x) => x.id === id);
    return this._run("", async () => {
      await this._service("set_favourite", { recipe_id: id, favourite: !r?.favourite });
      await this._load();
    });
  }

  _addPhotos(files) {
    for (const file of files || []) this._photos.push({ file, url: URL.createObjectURL(file) });
    this._render();
  }

  _removePhoto(i) {
    const [p] = this._photos.splice(i, 1);
    if (p) URL.revokeObjectURL(p.url);
    this._render();
  }

  _readPhotos() {
    if (!this._photos.length) return;
    const files = this._photos.map((p) => p.file);
    this._run("Reading the recipe card… (this can take a minute)", async () => {
      const images = [];
      for (const file of files) images.push(await this._upload(file));
      const servings = Number(this._servings) || undefined;
      const res = await this._service("import_from_photo", { images, ...(servings ? { servings } : {}) }, true);
      this._photos.forEach((p) => URL.revokeObjectURL(p.url));
      this._photos = [];
      await this._load();
      this._current = res.recipe;
      this._view = "edit";
    });
  }

  // Rendering

  _render() {
    const root = this.shadowRoot;
    if (!this._menu) {
      root.innerHTML = `<style>${STYLE}</style>
        <div class="toolbar"><span class="menu"></span><div class="title">Meals</div></div>
        <div class="content"></div>`;
      this._menu = document.createElement("ha-menu-button");
      this._menu.hass = this._hass;
      this._menu.narrow = this._narrow;
      root.querySelector(".menu").appendChild(this._menu);
    }
    const c = root.querySelector(".content");
    const top =
      (this._busy ? `<div class="banner busy">${esc(this._busy)}</div>` : "") +
      (this._error ? `<div class="banner error">${esc(this._error)}</div>` : "");
    if (this._view === "edit") c.innerHTML = top + this._editHtml();
    else if (this._view === "show") c.innerHTML = top + this._showHtml();
    else c.innerHTML = top + this._listHtml();
    this._bind(c);
  }

  _weekHtml() {
    const w = this._week;
    if (!w) return "";
    const meals = w.meals || [];
    const status =
      w.status === "planned"
        ? `${meals.length} meal${meals.length === 1 ? "" : "s"} chosen for this week`
        : "New week: pick this week's meals on the dashboard card, or tick them here";
    const next = w.next_reset ? new Date(w.next_reset).toLocaleString([], { weekday: "long", hour: "2-digit", minute: "2-digit" }) : "";
    return `<div class="card week">
      <div class="row"><h2>This week</h2><span class="muted">${esc(status)}${next ? ` · resets ${esc(next)}` : ""}</span></div>
      ${meals.length ? `<div class="chips">${meals.map((m) => `<span class="chip ${m.cooked ? "done" : ""}" data-show="${m.id}">${esc(m.name)}</span>`).join("")}</div>` : ""}
    </div>`;
  }

  _listHtml() {
    if (!this._loaded && !this._error) return `<div class="muted pad">Loading…</div>`;
    const q = this._search.toLowerCase();
    const list = this._recipes
      .filter((r) => !q || r.name.toLowerCase().includes(q) || (r.tags || []).some((t) => t.toLowerCase().includes(q)))
      .sort((a, b) => (b.favourite ? 1 : 0) - (a.favourite ? 1 : 0));
    return `${this._weekHtml()}
      <div class="card">
        <div class="row"><h2>Add a recipe</h2></div>
        <div class="add">
          <button class="primary" data-act="new">Type it in</button>
          <div class="inline">
            <input id="url" type="url" placeholder="Paste a HelloFresh or recipe link">
            <button data-act="url">Import link</button>
          </div>
          <div class="photos">
            <div class="label">Photos of a recipe card <span class="muted small">(add the front and the back, then read)</span></div>
            ${this._photos.length ? `<div class="thumbs">${this._photos
              .map((p, i) => `<div class="pthumb"><img src="${p.url}" alt=""><button class="x" data-rm="${i}" title="Remove">✕</button></div>`)
              .join("")}</div>` : ""}
            <div class="inline">
              <label class="file">📷 Add photos<input id="photo-pick" type="file" accept="image/*" multiple></label>
              <input id="photo-servings" type="number" min="1" max="6" placeholder="Servings" value="${esc(this._servings)}" title="Which serving size to read, if the card lists several">
              ${this._photos.length ? `<button class="primary" data-act="read">Read recipe (${this._photos.length} photo${this._photos.length === 1 ? "" : "s"})</button>` : ""}
            </div>
          </div>
        </div>
        <div class="muted small">In the HelloFresh app, tap Share on a recipe to get its link.</div>
      </div>
      <div class="card">
        <div class="row"><h2>Recipes (${this._recipes.length})</h2>
          <input id="search" type="search" placeholder="Search" value="${esc(this._search)}"></div>
        ${list.length ? "" : `<div class="muted pad">${this._recipes.length ? "No recipes match." : "No recipes yet."}</div>`}
        <div class="recipes">${list
          .map(
            (r) => `<div class="recipe">
              <div class="thumb" data-show="${r.id}">${r.image ? `<img src="${esc(r.image)}" alt="" loading="lazy">` : `<ha-icon icon="mdi:silverware-fork-knife"></ha-icon>`}</div>
              <div class="info" data-show="${r.id}">
                <div class="name">${esc(r.name)}</div>
                <div class="muted small">${[r.total_time ? `${r.total_time} min` : "", ...(r.tags || []).slice(0, 3)].filter(Boolean).map(esc).join(" · ")}</div>
              </div>
              <button class="star ${r.favourite ? "on-fav" : ""}" data-fav="${r.id}" title="Favourite">${r.favourite ? "★" : "☆"}</button>
              <button class="${this._inWeek(r.id) ? "on" : ""}" data-week="${r.id}" title="Add to or remove from this week">${this._inWeek(r.id) ? "✓ This week" : "+ This week"}</button>
            </div>`
          )
          .join("")}</div>
      </div>`;
  }

  _showHtml() {
    const r = this._recipes.find((x) => x.id === this._current?.id) || this._current;
    if (!r) return "";
    const facts = [
      r.prep_time ? `Prep ${r.prep_time} min` : "",
      r.total_time ? `Total ${r.total_time} min` : "",
      r.servings ? `Serves ${r.servings}` : "",
    ].filter(Boolean);
    return `<div class="card">
      <div class="row"><button data-act="back">← Recipes</button>
        <span><button class="${r.favourite ? "fav on-fav" : "fav"}" data-fav="${r.id}" title="Favourite">${r.favourite ? "★ Favourite" : "☆ Favourite"}</button>
          <label class="file">Change photo<input id="set-photo" type="file" accept="image/*"></label>
          <button data-act="edit">Edit</button> <button class="danger" data-act="delete">Delete</button></span></div>
      ${r.image ? `<img class="hero" src="${esc(r.image)}" alt="">` : ""}
      <h1>${esc(r.name)}</h1>
      ${r.description ? `<p>${esc(r.description)}</p>` : ""}
      <div class="muted">${facts.map(esc).join(" · ")}</div>
      ${(r.tags || []).length ? `<div class="chips">${r.tags.map((t) => `<span class="chip">${esc(t)}</span>`).join("")}</div>` : ""}
      <button class="${this._inWeek(r.id) ? "on" : "primary"}" data-week="${r.id}">${this._inWeek(r.id) ? "✓ In this week's meals" : "+ Add to this week"}</button>
      <h3>Ingredients</h3>
      <ul>${(r.ingredients || []).map((i) => `<li>${esc(ingredientLine(i))}</li>`).join("") || `<li class="muted">None listed</li>`}</ul>
      <h3>Method</h3>
      <ol>${(r.steps || []).map((s) => `<li>${esc(s.text)}${s.image ? `<br><img class="step" src="${esc(s.image)}" alt="">` : ""}</li>`).join("") || `<li class="muted">None listed</li>`}</ol>
      ${r.source_url ? `<p class="small"><a href="${esc(r.source_url)}" target="_blank" rel="noreferrer">Original recipe</a></p>` : ""}
    </div>`;
  }

  _editHtml() {
    const r = this._current || EMPTY;
    const isNew = !r.id;
    const opt = (v, label) => `<option value="${v}" ${r.meal_type === v ? "selected" : ""}>${label}</option>`;
    return `<div class="card">
      <div class="row"><button data-act="cancel">← Back</button>
        <span class="muted">${isNew ? "New recipe" : r.source && r.source !== "manual" ? "Imported. Check it over, then save." : "Edit recipe"}</span></div>
      <form class="recipe">
        <label>Name<input name="name" required value="${esc(r.name)}"></label>
        <label>Description<textarea name="description" rows="2">${esc(r.description)}</textarea></label>
        <div class="grid">
          <label>Servings<input name="servings" type="number" min="1" value="${esc(r.servings ?? "")}"></label>
          <label>Prep (min)<input name="prep_time" type="number" min="0" value="${esc(r.prep_time ?? "")}"></label>
          <label>Total (min)<input name="total_time" type="number" min="0" value="${esc(r.total_time ?? "")}"></label>
          <label>Meal<select name="meal_type">${opt("breakfast", "Breakfast")}${opt("lunch", "Lunch")}${opt("dinner", "Dinner")}</select></label>
        </div>
        <label>Tags (comma separated)<input name="tags" value="${esc((r.tags || []).join(", "))}"></label>
        <label>Image link<input name="image" value="${esc(r.image ?? "")}" placeholder="https://… or /local/recipes/dish.jpg"></label>
        <label>Ingredients, one per line<textarea name="ingredients" rows="8" placeholder="200 g rice&#10;1 tbsp olive oil">${esc((r.ingredients || []).map(ingredientLine).join("\n"))}</textarea></label>
        <label>Steps, one per line<textarea name="steps" rows="8" placeholder="Boil the kettle.&#10;Cook the rice.">${esc((r.steps || []).map((s) => s.text).join("\n"))}</textarea></label>
        ${this._inWeek(r.id) ? "" : `<label class="check"><input type="checkbox" name="add_to_week"> Add to this week's meals</label>`}
        <div class="row"><span></span><button class="primary" type="submit">Save</button></div>
      </form>
    </div>`;
  }

  _bind(c) {
    c.querySelectorAll("[data-show]").forEach((el) => el.addEventListener("click", () => this._show(el.dataset.show)));
    c.querySelectorAll("[data-week]").forEach((el) =>
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        this._toggleWeek(el.dataset.week);
      })
    );
    c.querySelectorAll("[data-fav]").forEach((el) =>
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        this._toggleFavourite(el.dataset.fav);
      })
    );
    c.querySelector("#set-photo")?.addEventListener("change", (e) => this._setPhoto([...e.target.files]));
    const act = (name, fn) => c.querySelector(`[data-act="${name}"]`)?.addEventListener("click", fn);
    act("new", () => this._edit(null));
    act("url", () => this._importUrl());
    act("back", () => { this._view = "list"; this._render(); });
    act("cancel", () => { this._view = this._current?.id ? "show" : "list"; this._render(); });
    act("edit", () => this._edit(this._recipes.find((x) => x.id === this._current.id)));
    act("delete", () => this._delete(this._current.id));
    c.querySelector("#url")?.addEventListener("keydown", (e) => e.key === "Enter" && this._importUrl());
    c.querySelector("#photo-pick")?.addEventListener("change", (e) => this._addPhotos([...e.target.files]));
    c.querySelector("#photo-servings")?.addEventListener("input", (e) => (this._servings = e.target.value));
    c.querySelectorAll("[data-rm]").forEach((el) => el.addEventListener("click", () => this._removePhoto(Number(el.dataset.rm))));
    act("read", () => this._readPhotos());
    const search = c.querySelector("#search");
    search?.addEventListener("input", (e) => {
      this._search = e.target.value;
      const pos = e.target.selectionStart;
      this._render();
      const s = this.shadowRoot.querySelector("#search");
      s.focus();
      s.setSelectionRange(pos, pos);
    });
    c.querySelector("form.recipe")?.addEventListener("submit", (e) => {
      e.preventDefault();
      this._save();
    });
  }
}

const STYLE = `
  :host { display: block; background: var(--primary-background-color); min-height: 100vh; color: var(--primary-text-color);
          font-family: var(--paper-font-body1_-_font-family, Roboto, sans-serif); }
  .toolbar { display: flex; align-items: center; height: var(--header-height, 56px); padding: 0 12px; gap: 8px;
             background: var(--app-header-background-color, var(--primary-color)); color: var(--app-header-text-color, white); }
  .title { font-size: 20px; }
  .content { max-width: 860px; margin: 0 auto; padding: 16px; display: flex; flex-direction: column; gap: 16px; }
  .card { background: var(--card-background-color, white); border-radius: var(--ha-card-border-radius, 12px);
          box-shadow: var(--ha-card-box-shadow, none); border: 1px solid var(--divider-color); padding: 16px;
          display: flex; flex-direction: column; gap: 10px; }
  .row { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; }
  h1 { margin: 4px 0; font-size: 24px; } h2 { margin: 0; font-size: 18px; } h3 { margin: 12px 0 0; }
  .muted { color: var(--secondary-text-color); } .small { font-size: 13px; } .pad { padding: 12px 0; }
  button, .file { font: inherit; padding: 8px 14px; border-radius: 18px; border: 1px solid var(--divider-color);
           background: transparent; color: var(--primary-text-color); cursor: pointer; white-space: nowrap; }
  button.primary { background: var(--primary-color); color: var(--text-primary-color, white); border-color: transparent; }
  button { align-self: flex-start; }
  .row button, .inline button, .recipe button { align-self: auto; }
  button.on { background: var(--success-color, #43a047); color: white; border-color: transparent; }
  button.star { border: none; font-size: 22px; padding: 4px 8px; color: var(--secondary-text-color); }
  .on-fav { color: #ff9800 !important; }
  button.danger { color: var(--error-color, #db4437); }
  .file input { display: none; }
  input, textarea, select { font: inherit; padding: 8px 10px; border-radius: 8px; border: 1px solid var(--divider-color);
           background: var(--secondary-background-color, transparent); color: var(--primary-text-color); box-sizing: border-box; }
  .add { display: flex; flex-direction: column; gap: 10px; align-items: flex-start; }
  .inline { display: flex; gap: 8px; width: 100%; flex-wrap: wrap; align-items: center; }
  .photos { display: flex; flex-direction: column; gap: 8px; width: 100%; }
  .label { font-size: 14px; }
  .thumbs { display: flex; gap: 8px; flex-wrap: wrap; }
  .pthumb { position: relative; width: 96px; height: 96px; border-radius: 8px; overflow: hidden; border: 1px solid var(--divider-color); }
  .pthumb img { width: 100%; height: 100%; object-fit: cover; }
  .pthumb .x { position: absolute; top: 4px; right: 4px; padding: 0; width: 24px; height: 24px; border-radius: 50%;
               background: rgba(0,0,0,.6); color: white; border: none; font-size: 12px; line-height: 24px; }
  .inline #url { flex: 1; min-width: 200px; } #photo-servings { width: 110px; }
  #search { width: 200px; }
  .recipes { display: flex; flex-direction: column; }
  .recipe { display: flex; align-items: center; gap: 12px; padding: 8px 0; border-top: 1px solid var(--divider-color); }
  .thumb { width: 56px; height: 56px; border-radius: 8px; overflow: hidden; flex: none; cursor: pointer;
           display: flex; align-items: center; justify-content: center; background: var(--secondary-background-color); }
  .thumb img { width: 100%; height: 100%; object-fit: cover; }
  .info { flex: 1; cursor: pointer; min-width: 0; } .name { font-weight: 500; }
  .chips { display: flex; gap: 6px; flex-wrap: wrap; }
  .chip { padding: 4px 10px; border-radius: 12px; background: var(--secondary-background-color); font-size: 13px; cursor: default; }
  .week .chip { cursor: pointer; } .chip.done { text-decoration: line-through; opacity: .6; }
  .hero { width: 100%; max-height: 320px; object-fit: cover; border-radius: 8px; }
  img.step { max-width: 240px; border-radius: 6px; margin-top: 6px; }
  ol li, ul li { margin: 6px 0; line-height: 1.4; }
  form { display: flex; flex-direction: column; gap: 12px; }
  label { display: flex; flex-direction: column; gap: 4px; font-size: 14px; color: var(--secondary-text-color); }
  label.check { flex-direction: row; align-items: center; gap: 8px; color: var(--primary-text-color); }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 12px; }
  .banner { padding: 10px 14px; border-radius: 8px; }
  .busy { background: var(--info-color, #039be5); color: white; }
  .error { background: var(--error-color, #db4437); color: white; }
`;

customElements.define("meal-planner-panel", MealPlannerPanel);
