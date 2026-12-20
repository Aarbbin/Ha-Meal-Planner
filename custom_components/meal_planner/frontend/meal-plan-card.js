/*
 * Meal Plan Card for Home Assistant  (v0.4.3)
 *
 * Shows this week's chosen meals as a list. Tap a meal for its ingredients and method.
 * After the weekly reset (Sunday 17:00 by default, run by the meal_planner integration)
 * the card shows all saved recipes to tick, confirmed with a Done button.
 *
 * Reads:
 *   sensor.meal_plan
 *     state         number of meals chosen this week
 *     attributes    status ("planning" | "planned"), week_start, next_reset, confirmed_at,
 *                   meals: [recipe]
 *   sensor.meal_planner_recipes
 *     attributes    recipes: [{ id, name, image, tags, total_time, description }], last_week: [id]
 * recipe: { id, name, meal_type, image, description, prep_time, total_time, servings, tags,
 *           source, cooked, ingredients: [{name, quantity, unit, note}], steps: [{text, image}] }
 *
 * Calls:
 *   meal_planner.set_week_meals { recipe_ids }       (Done button)
 *   meal_planner.set_cooked     { recipe_id, cooked } (tick a meal as cooked, if the service exists)
 *   meal_planner.set_favourite  { recipe_id, favourite } (star in the tick list, if the service exists)
 *   websocket meal_planner/recipe { recipe_id }      (view a recipe from the tick list)
 */

const CARD_VERSION = "0.4.3";

const SOURCE_LABELS = { hellofresh: "HelloFresh", gousto: "Gousto", web: "Web link", manual: "Added by hand" };

const esc = (v) =>
  String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const safeUrl = (u) => {
  if (!u) return "";
  const s = String(u).trim();
  return /^(https?:\/\/|\/)/i.test(s) ? s : "";
};

const fmtMinutes = (m) => {
  const n = Number(m);
  if (!n || n <= 0) return "";
  if (n < 60) return `${n} min`;
  const h = Math.floor(n / 60);
  const r = n % 60;
  return r ? `${h} h ${r} min` : `${h} h`;
};

const fmtQty = (q) => {
  if (q === null || q === undefined || q === "") return "";
  const n = Number(q);
  if (Number.isNaN(n)) return String(q);
  const whole = Math.floor(n);
  const frac = n - whole;
  const fracs = [[0.25, "¼"], [0.333, "⅓"], [0.5, "½"], [0.667, "⅔"], [0.75, "¾"]];
  for (const [v, sym] of fracs) if (Math.abs(frac - v) < 0.02) return whole ? `${whole}${sym}` : sym;
  if (frac < 0.02) return String(whole);
  return String(Math.round(n * 10) / 10);
};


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

class MealPlanCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._open = null; // recipe shown in the dialog
    this._servings = null;
    this._checked = new Set(); // ingredient/step ticks in the dialog
    this._editing = false; // tick list opened by "Change meals"
    this._picked = null; // Set of recipe ids ticked in the list
    this._filter = "";
    this._favOnly = false; // tick list: show favourites only
    this._favOverride = new Map(); // id -> bool, shown until the entity catches up
    this._saving = false;
    this._error = "";
    this._lastSig = null;
  }

  static getStubConfig() {
    return { entity: "sensor.meal_plan", recipes_entity: "sensor.meal_planner_recipes" };
  }

  static getConfigForm() {
    return {
      schema: [
        { name: "entity", required: true, selector: { entity: { domain: "sensor" } } },
        { name: "recipes_entity", selector: { entity: { domain: "sensor" } } },
        { name: "title", selector: { text: {} } },
        {
          name: "tile_style",
          selector: { select: { mode: "dropdown", options: [
            { value: "dark", label: "Dark tiles" },
            { value: "theme", label: "Follow my theme" },
          ] } },
        },
        { name: "accent_color", selector: { text: {} } },
        {
          name: "layout",
          selector: { select: { mode: "dropdown", options: [
            { value: "large", label: "Large tiles" },
            { value: "list", label: "Slim list" },
            { value: "tiles", label: "Two-column tiles" },
          ] } },
        },
        { name: "visible_meals", selector: { number: { min: 0, max: 30, mode: "box" } } },
        {
          type: "grid",
          name: "",
          schema: [
            { name: "show_images", selector: { boolean: {} } },
            { name: "compact", selector: { boolean: {} } },
          ],
        },
      ],
      computeLabel: (s) =>
        ({
          entity: "Meal plan entity",
          recipes_entity: "Saved recipes entity",
          title: "Title",
          show_images: "Show images",
          compact: "Compact layout",
          tile_style: "Tile style",
          accent_color: "Accent colour (CSS, e.g. #ff7a1a)",
          layout: "Layout",
          visible_meals: "Meals shown before scrolling (0 = show all)",
        }[s.name]),
    };
  }

  setConfig(config) {
    if (!config) throw new Error("Invalid configuration");
    this._config = {
      entity: "sensor.meal_plan",
      title: "This week's meals",
      recipes_entity: "sensor.meal_planner_recipes",
      show_images: true,
      compact: false,
      tile_style: "dark",
      visible_meals: 5,
      layout: "list",
      ...config,
    };
    this.setAttribute("tile-style", this._config.tile_style === "theme" ? "theme" : "dark");
    if (this._config.accent_color) this.style.setProperty("--meal-accent", this._config.accent_color);
    else this.style.removeProperty("--meal-accent");
    this._lastSig = null;
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    mpWatchForUpdates(hass, "card");
    if (!this._config) return;
    const a = hass.states[this._config.entity];
    const b = hass.states[this._config.recipes_entity];
    const sig = `${a?.last_updated}|${b?.last_updated}|${hass.locale?.language}`;
    if (sig !== this._lastSig) {
      this._lastSig = sig;
      // Keep the ticks while someone is choosing; refresh everything else.
      if (!this._isPicking()) this._picked = null;
      this._render();
    }
  }

  getCardSize() {
    return this._config?.compact ? 3 : 6;
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6, rows: "auto" };
  }

  // ---------- data ----------

  _plan() {
    const st = this._hass?.states[this._config.entity];
    const a = st?.attributes || {};
    const meals = Array.isArray(a.meals) ? a.meals : [];
    return {
      state: st,
      status: a.status || (meals.length ? "planned" : "planning"),
      meals,
      nextReset: a.next_reset,
    };
  }

  _library() {
    const st = this._hass?.states[this._config.recipes_entity];
    const list = Array.isArray(st?.attributes?.recipes) ? st.attributes.recipes : [];
    // Favourites first, then by name. The order is kept while the list is open so
    // starring a recipe doesn't make the tiles jump under your finger.
    const items = list.map((r) => ({ ...r, favourite: this._isFav(r) }));
    const key = items.map((r) => r.id).sort().join("|");
    if (!this._order || this._orderKey !== key) {
      this._orderKey = key;
      this._order = items
        .slice()
        .sort((x, y) => (y.favourite - x.favourite) || String(x.name).localeCompare(String(y.name)))
        .map((r) => String(r.id));
    }
    const pos = new Map(this._order.map((id, i) => [id, i]));
    return items.sort((x, y) => pos.get(String(x.id)) - pos.get(String(y.id)));
  }

  _isFav(r) {
    const id = String(r.id);
    if (this._favOverride.has(id)) {
      if (!!r.favourite === this._favOverride.get(id)) this._favOverride.delete(id);
      else return this._favOverride.get(id);
    }
    return !!r.favourite;
  }

  _lastWeek() {
    const st = this._hass?.states[this._config.recipes_entity];
    return new Set((st?.attributes?.last_week || []).map(String));
  }

  _isPicking() {
    return this._editing || this._plan().status === "planning";
  }

  _hasService(name) {
    return !!this._hass?.services?.meal_planner?.[name];
  }

  _lang() {
    return this._hass?.locale?.language || this._hass?.language || navigator.language || "en-GB";
  }

  _fmtWhen(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleString(this._lang(), { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
  }

  async _done() {
    const ids = [...(this._picked || [])];
    this._saving = true;
    this._error = "";
    this._render();
    try {
      await this._hass.callService("meal_planner", "set_week_meals", { recipe_ids: ids });
      this._editing = false;
      this._picked = null;
      this._filter = "";
      this._favOnly = false;
      this._order = null;
    } catch (e) {
      this._error = `Couldn't save: ${e?.message || e}`;
    }
    this._saving = false;
    this._render();
  }

  async _openFromLibrary(id) {
    const inWeek = this._plan().meals.find((m) => String(m.id) === String(id));
    if (inWeek) return this._showRecipe(inWeek);
    try {
      const r = await this._hass.callWS({ type: "meal_planner/recipe", recipe_id: id });
      this._showRecipe(r.recipe || r);
    } catch (e) {
      this._error = `Couldn't load that recipe: ${e?.message || e}`;
      this._render();
    }
  }

  _showRecipe(r) {
    this._open = r;
    this._servings = null;
    this._checked = new Set();
    this._render();
  }

  // ---------- rendering ----------

  _render() {
    if (!this._config) return;
    const plan = this._hass ? this._plan() : null;
    let body;
    let sub = "";
    if (!this._hass) {
      body = `<div class="msg">Loading…</div>`;
    } else if (!plan.state) {
      body = `<div class="msg warn">Entity <code>${esc(this._config.entity)}</code> not found. Is the Meal Planner integration installed?</div>`;
    } else if (this._isPicking()) {
      body = this._renderPicker(plan);
      sub = this._editing ? "Change this week's meals" : "New week: tick this week's meals";
    } else {
      body = this._renderWeek(plan);
      const reset = this._fmtWhen(plan.nextReset);
      sub = reset ? `New week starts ${reset}` : "";
    }

    this.shadowRoot.innerHTML = `
      <style>${STYLES}</style>
      <ha-card>
        <div class="header">
          <ha-icon icon="mdi:silverware-fork-knife"></ha-icon>
          <div>
            <div class="title">${esc(this._config.title)}</div>
            ${sub ? `<div class="sub">${esc(sub)}</div>` : ""}
          </div>
        </div>
        ${this._error ? `<div class="msg warn">${esc(this._error)}</div>` : ""}
        ${body}
      </ha-card>
      ${this._open ? this._renderDialog(this._open) : ""}
    `;
    this._bind();
    this._limitHeight();
    requestAnimationFrame(() => this._limitHeight());
    if (!this._resizeObs && window.ResizeObserver) {
      this._resizeObs = new ResizeObserver(() => this._limitHeight());
      this._resizeObs.observe(this);
    }
  }

  _plate(m) {
    if (!this._config.show_images || this._config.compact) return "";
    const img = safeUrl(m.image);
    return `<div class="plate">${
      img ? `<img src="${esc(img)}" alt="" loading="lazy">` : `<ha-icon icon="mdi:silverware-fork-knife"></ha-icon>`
    }</div>`;
  }

  // One recipe tile, shared by the week list and the Sunday tick list.
  _tile(m, { mode, picked = false, lastWeek = false, canCook = false }) {
    const time = Number(m.total_time) > 0 ? Number(m.total_time) : null;
    const pill = lastWeek ? "Last week" : "";
    const stats = [
      time
        ? `<div class="stat"><ha-icon icon="mdi:clock-time-four"></ha-icon><div><b>${esc(time >= 60 ? fmtMinutes(time).replace(" min", "m") : time)}</b><small>${time >= 60 ? "" : "min"}</small></div></div>`
        : "",
      m.servings
        ? `<div class="stat"><ha-icon icon="mdi:account-group"></ha-icon><div><b>${esc(m.servings)}</b><small>serves</small></div></div>`
        : "",
    ].join("");
    const action = mode === "pick" ? `data-pick="${esc(m.id)}" aria-pressed="${picked}"` : `data-recipe="${esc(m.id)}"`;
    const corner =
      mode === "pick"
        ? `<span class="check ${picked ? "on" : ""}"><ha-icon icon="mdi:check"></ha-icon></span>`
        : canCook
        ? `<button class="check cook ${m.cooked ? "on" : ""}" data-cook="${esc(m.id)}" title="${m.cooked ? "Mark as not cooked" : "Mark as cooked"}"><ha-icon icon="mdi:check"></ha-icon></button>`
        : "";
    return `
      <div class="tile ${picked ? "picked" : ""} ${m.cooked && mode !== "pick" ? "cooked" : ""}">
        <button class="tile-main" ${action}>
          <div class="tile-text">
            ${pill ? `<span class="pill ${lastWeek ? "last" : ""}">${esc(pill)}</span>` : ""}
            <div class="name">${esc(m.name || "Untitled recipe")}</div>
            ${stats ? `<div class="stats">${stats}</div>` : ""}
          </div>
          ${this._plate(m)}
        </button>
        ${corner}
        ${mode === "pick" ? `<button class="view" data-view="${esc(m.id)}" title="View recipe"><ha-icon icon="mdi:book-open-variant"></ha-icon></button>` : ""}
        ${
          mode === "pick" && this._hasService("set_favourite")
            ? `<button class="star ${m.favourite ? "on" : ""}" data-fav="${esc(m.id)}" title="${m.favourite ? "Remove from favourites" : "Add to favourites"}"><ha-icon icon="${m.favourite ? "mdi:star" : "mdi:star-outline"}"></ha-icon></button>`
            : ""
        }
      </div>`;
  }

  _renderWeek(plan) {
    const canCook = this._hasService("set_cooked");
    const list = plan.meals.length
      ? `<div class="grid ${this._gridClass()}">${plan.meals
          .map((m) => this._tile(m, { mode: "week", canCook }))
          .join("")}</div>`
      : `<div class="msg">No meals chosen for this week.</div>`;
    return `${list}
      <div class="actions">
        <button class="btn" data-act="edit"><ha-icon icon="mdi:pencil"></ha-icon>${plan.meals.length ? "Change meals" : "Choose meals"}</button>
      </div>`;
  }

  _renderPicker(plan) {
    const lib = this._library();
    const last = this._lastWeek();
    if (!this._picked) {
      // Editing starts from this week's meals; after a reset nothing is ticked.
      this._picked = new Set(this._editing ? plan.meals.map((m) => String(m.id)) : []);
    }
    if (!lib.length) {
      return `<div class="msg">No saved recipes yet. Add some in the Meals panel first.</div>
        ${this._editing ? `<div class="actions"><button class="btn flat" data-act="cancel">Cancel</button></div>` : ""}`;
    }
    const favCount = lib.filter((r) => r.favourite).length;
    const n = this._picked.size;
    const canFav = this._hasService("set_favourite");
    return `
      <div class="toolbar">
        <div class="search-wrap">
          <ha-icon icon="mdi:magnify"></ha-icon>
          <input class="search" type="search" placeholder="Search recipes" value="${esc(this._filter)}">
        </div>
        ${
          canFav || favCount
            ? `<div class="chips">
                <button class="fchip ${this._favOnly ? "" : "on"}" data-act="all">All <span>${lib.length}</span></button>
                <button class="fchip ${this._favOnly ? "on" : ""}" data-act="favs"><ha-icon icon="mdi:star"></ha-icon>Favourites <span>${favCount}</span></button>
              </div>`
            : ""
        }
      </div>
      <div class="pick-results">${this._renderPickResults(lib)}</div>
      <div class="actions sticky">
        <span class="count">${n} ${n === 1 ? "meal" : "meals"} ticked</span>
        ${this._editing ? `<button class="btn flat" data-act="cancel">Cancel</button>` : ""}
        <button class="btn primary" data-act="done" ${this._saving ? "disabled" : ""}>
          <ha-icon icon="mdi:check"></ha-icon>${this._saving ? "Saving…" : "Done"}
        </button>
      </div>`;
  }
  // The tiles under the search box. Typing re-renders only this part, so the search box
  // keeps focus and phone keyboards stay open.
  _renderPickResults(lib = this._library()) {
    const last = this._lastWeek();
    const favCount = lib.filter((r) => r.favourite).length;
    const words = this._filter.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const shown = lib.filter((r) => {
      if (this._favOnly && !r.favourite) return false;
      if (!words.length) return true;
      const hay = `${r.name} ${(r.tags || []).join(" ")} ${r.description || ""} ${r.meal_type || ""}`.toLowerCase();
      return words.every((w) => hay.includes(w));
    });
    return `
      <div class="grid picking ${this._gridClass()}">
        ${shown
          .map((r) => this._tile(r, { mode: "pick", picked: this._picked.has(String(r.id)), lastWeek: last.has(String(r.id)) }))
          .join("")}
      </div>
      ${
        shown.length
          ? ""
          : `<div class="msg">${this._favOnly && !favCount ? "No favourites yet. Tap the star on a recipe to add it." : "No recipes match."}</div>`
      }`;
  }

  _gridClass() {
    if (this._config.compact) return "compact";
    return ["list", "tiles"].includes(this._config.layout) ? this._config.layout : "";
  }

  // Show about `visible_meals` tiles, then scroll inside the card for the rest.
  _limitHeight() {
    const limit = Number(this._config?.visible_meals);
    this.shadowRoot.querySelectorAll(".grid").forEach((grid) => {
      grid.style.maxHeight = "";
      grid.classList.remove("scroll");
      const tiles = grid.children;
      if (!(limit > 0) || tiles.length <= limit) return;
      const nth = tiles[limit - 1];
      const height = nth.offsetTop + nth.offsetHeight - grid.offsetTop;
      if (height <= 0) return; // not laid out yet
      grid.classList.add("scroll");
      // Never taller than most of the screen, so Done stays in reach on a phone.
      grid.style.maxHeight = `min(${height + 4}px, 68vh)`;
    });
  }

  _renderDialog(r) {
    const baseServ = Number(r.servings) || 0;
    const serv = this._servings || baseServ;
    const factor = baseServ ? serv / baseServ : 1;
    const img = safeUrl(r.image);
    const ingredients = Array.isArray(r.ingredients) ? r.ingredients : [];
    const steps = Array.isArray(r.steps) ? r.steps : [];
    const meta = [
      r.prep_time ? `<span><ha-icon icon="mdi:knife"></ha-icon>Prep ${esc(fmtMinutes(r.prep_time))}</span>` : "",
      r.total_time ? `<span><ha-icon icon="mdi:clock-outline"></ha-icon>Total ${esc(fmtMinutes(r.total_time))}</span>` : "",
      baseServ
        ? `<span class="serv"><ha-icon icon="mdi:account-group"></ha-icon>
             <button class="mini" data-act="serv-" title="Fewer">−</button>
             ${esc(serv)} servings
             <button class="mini" data-act="serv+" title="More">+</button></span>`
        : "",
    ].join("");

    return `
      <div class="overlay" data-act="close">
        <div class="dialog" role="dialog" aria-modal="true" aria-label="${esc(r.name)}">
          <button class="icon-btn close" data-act="close" title="Close"><ha-icon icon="mdi:close"></ha-icon></button>
          ${img ? `<img class="hero" src="${esc(img)}" alt="">` : ""}
          <div class="dialog-body">
            <h2>${esc(r.name)}</h2>
            ${r.description ? `<p class="desc">${esc(r.description)}</p>` : ""}
            <div class="dmeta">${meta}</div>
            ${
              Array.isArray(r.tags) && r.tags.length
                ? `<div class="tags">${r.tags.map((t) => `<span class="chip">${esc(t)}</span>`).join("")}</div>`
                : ""
            }
            <div class="cols">
              <section>
                <h3>Ingredients</h3>
                ${
                  ingredients.length
                    ? `<ul class="ingredients">${ingredients
                        .map((ing, i) => {
                          const key = `i${i}`;
                          const raw = ing.quantity;
                          const q =
                            raw === null || raw === undefined || raw === ""
                              ? ""
                              : fmtQty(Number.isNaN(Number(raw)) ? raw : Number(raw) * factor);
                          return `<li class="${this._checked.has(key) ? "done" : ""}" data-tick="${key}">
                            <span class="cbox"></span>
                            <span><b>${esc([q, ing.unit].filter(Boolean).join(" "))}</b> ${esc(ing.name)}${
                            ing.note ? ` <i>(${esc(ing.note)})</i>` : ""
                          }</span></li>`;
                        })
                        .join("")}</ul>`
                    : `<div class="empty">No ingredients listed</div>`
                }
              </section>
              <section>
                <h3>Method</h3>
                ${
                  steps.length
                    ? `<ol class="steps">${steps
                        .map((s, i) => {
                          const key = `s${i}`;
                          const text = typeof s === "string" ? s : s.text;
                          const simg = typeof s === "object" ? safeUrl(s.image) : "";
                          return `<li class="${this._checked.has(key) ? "done" : ""}" data-tick="${key}">
                            <span class="num">${i + 1}</span>
                            <div><p>${esc(text)}</p>${simg ? `<img src="${esc(simg)}" alt="" loading="lazy">` : ""}</div>
                          </li>`;
                        })
                        .join("")}</ol>`
                    : `<div class="empty">No steps listed</div>`
                }
              </section>
            </div>
            ${r.source ? `<div class="source">Source: ${esc(SOURCE_LABELS[r.source] || r.source)}</div>` : ""}
          </div>
        </div>
      </div>`;
  }

  _bind() {
    const root = this.shadowRoot;
    this._bindClicks(root);

    const search = root.querySelector(".search");
    if (search) {
      // Update only the results, never the input itself: replacing a focused input closes
      // the on-screen keyboard on phones after every letter.
      search.addEventListener("input", () => {
        this._filter = search.value;
        const box = root.querySelector(".pick-results");
        if (!box) return;
        box.innerHTML = this._renderPickResults();
        this._bindClicks(box);
        this._limitHeight();
      });
    }

    if (!this._escBound) {
      this._escBound = (e) => {
        if (e.key === "Escape" && this._open) {
          this._open = null;
          this._render();
        }
      };
      window.addEventListener("keydown", this._escBound);
    }
  }

  _bindClicks(scope) {
    const root = this.shadowRoot;
    const on = (sel, fn) => scope.querySelectorAll(sel).forEach((el) => el.addEventListener("click", (ev) => fn(el, ev)));

    on("[data-recipe]", (el) => {
      const r = this._plan().meals.find((m) => String(m.id) === el.dataset.recipe);
      if (r) this._showRecipe(r);
    });
    on("[data-view]", (el) => this._openFromLibrary(el.dataset.view));
    on("[data-fav]", async (el) => {
      const id = el.dataset.fav;
      const r = this._library().find((x) => String(x.id) === id);
      if (!r) return;
      const next = !r.favourite;
      this._favOverride.set(id, next);
      this._render();
      try {
        await this._hass.callService("meal_planner", "set_favourite", { recipe_id: r.id, favourite: next });
      } catch (e) {
        this._favOverride.delete(id);
        this._error = `Couldn't update favourite: ${e?.message || e}`;
        this._render();
      }
    });
    on("[data-pick]", (el) => {
      const id = el.dataset.pick;
      this._picked.has(id) ? this._picked.delete(id) : this._picked.add(id);
      this._render();
    });
    on("[data-cook]", async (el) => {
      const m = this._plan().meals.find((x) => String(x.id) === el.dataset.cook);
      if (!m) return;
      try {
        await this._hass.callService("meal_planner", "set_cooked", { recipe_id: m.id, cooked: !m.cooked });
      } catch (e) {
        this._error = `Couldn't update: ${e?.message || e}`;
        this._render();
      }
    });
    on("[data-tick]", (el) => {
      const k = el.dataset.tick;
      this._checked.has(k) ? this._checked.delete(k) : this._checked.add(k);
      el.classList.toggle("done");
    });
    on("[data-act]", (el, ev) => {
      const act = el.dataset.act;
      if (act === "close") {
        if (el.classList.contains("overlay") && ev.target !== el) return;
        ev.stopPropagation();
        this._open = null;
        this._render();
      } else if (act === "edit") {
        this._editing = true;
        this._order = null;
        this._picked = null;
        this._error = "";
        this._render();
      } else if (act === "cancel") {
        this._editing = false;
        this._order = null;
        this._picked = null;
        this._filter = "";
        this._error = "";
        this._render();
      } else if (act === "all" || act === "favs") {
        this._favOnly = act === "favs";
        this._render();
      } else if (act === "done") {
        this._done();
      } else if (act === "serv-" || act === "serv+") {
        ev.stopPropagation();
        const base = Number(this._open.servings) || 1;
        const cur = this._servings || base;
        this._servings = Math.max(1, cur + (act === "serv+" ? 1 : -1));
        const scroll = root.querySelector(".dialog")?.scrollTop;
        this._render();
        const dlg = root.querySelector(".dialog");
        if (dlg && scroll) dlg.scrollTop = scroll;
      }
    });
  }

  disconnectedCallback() {
    if (this._escBound) window.removeEventListener("keydown", this._escBound);
    this._escBound = null;
    this._resizeObs?.disconnect();
    this._resizeObs = null;
  }
}

const STYLES = `
  :host { display: block;
    --meal-accent: #ff7a1a;
    --meal-tile-bg: #141416; --meal-tile-fg: #f5f5f5; --meal-tile-muted: rgba(255,255,255,.6);
    --meal-tile-border: rgba(255,255,255,.08); --meal-pill-bg: rgba(255,255,255,.04); --meal-pill-border: rgba(255,255,255,.28); }
  :host([tile-style="theme"]) {
    --meal-tile-bg: var(--secondary-background-color, #f3f3f3); --meal-tile-fg: var(--primary-text-color);
    --meal-tile-muted: var(--secondary-text-color); --meal-tile-border: var(--divider-color, rgba(0,0,0,.1));
    --meal-pill-bg: transparent; --meal-pill-border: var(--divider-color, rgba(0,0,0,.25)); }
  ha-card { padding: 12px 16px 16px; }
  ha-icon { --mdc-icon-size: 18px; }
  button { font: inherit; color: inherit; }
  .header { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; }
  .header > ha-icon { color: var(--meal-accent); --mdc-icon-size: 24px; }
  .title { font-size: 1.15rem; font-weight: 500; }
  .sub { font-size: .82rem; color: var(--secondary-text-color); }
  .icon-btn { background: none; border: none; cursor: pointer; padding: 8px; border-radius: 50%; display: inline-flex; color: var(--secondary-text-color); flex: none; }
  .icon-btn:hover { background: var(--secondary-background-color, rgba(127,127,127,.12)); }
  .msg { padding: 12px 4px; color: var(--secondary-text-color); }
  .msg.warn { color: var(--error-color, #db4437); }
  .empty { color: var(--secondary-text-color); font-style: italic; font-size: .9rem; }

  /* Recipe tiles: dark rounded cards with a round plate photo on the right. */
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 280px), 1fr)); gap: 12px; }
  .grid.scroll { overflow-y: auto; overscroll-behavior: contain; padding: 2px 4px 2px 0; scrollbar-width: thin; }
  .tile { position: relative; border-radius: 22px; overflow: hidden; background: var(--meal-tile-bg);
          border: 1px solid var(--meal-tile-border); box-shadow: 0 4px 14px rgba(0,0,0,.18); transition: transform .12s, border-color .12s; }
  .tile:hover { transform: translateY(-1px); }
  .tile-main { display: flex; align-items: stretch; width: 100%; min-height: 132px; padding: 0; border: none; background: none; cursor: pointer; text-align: left; color: var(--meal-tile-fg); }
  .tile-text { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 8px; padding: 14px 4px 14px 16px; position: relative; z-index: 1; }
  .pill { align-self: flex-start; font-size: .72rem; font-weight: 500; padding: 3px 9px; border-radius: 8px;
          border: 1px solid var(--meal-pill-border); color: var(--meal-tile-fg); background: var(--meal-pill-bg); text-transform: capitalize; white-space: nowrap; }
  .pill.last { color: var(--meal-accent); border-color: color-mix(in srgb, var(--meal-accent) 50%, transparent); text-transform: none; }
  .name { font-size: 1.05rem; font-weight: 700; line-height: 1.25; display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
  .stats { display: flex; gap: 16px; margin-top: auto; }
  .stat { display: flex; align-items: flex-start; gap: 6px; }
  .stat ha-icon { --mdc-icon-size: 18px; color: var(--meal-accent); margin-top: 1px; }
  .stat b { display: block; font-size: .95rem; line-height: 1.1; }
  .stat small { display: block; font-size: .72rem; color: var(--meal-tile-muted); }
  .plate { flex: none; width: 128px; position: relative; display: flex; align-items: center; justify-content: flex-end; }
  .plate img, .plate ha-icon { width: 150px; height: 150px; border-radius: 50%; object-fit: cover; margin-right: -38px;
          box-shadow: -6px 0 18px rgba(0,0,0,.45); }
  .plate ha-icon { display: flex; align-items: center; justify-content: center; --mdc-icon-size: 46px; color: var(--meal-accent);
          background: radial-gradient(circle at 40% 40%, color-mix(in srgb, var(--meal-accent) 22%, var(--meal-tile-bg)), var(--meal-tile-bg) 72%);
          border: 1px solid var(--meal-tile-border); }
  :host([tile-style="theme"]) .plate img, :host([tile-style="theme"]) .plate ha-icon { box-shadow: -4px 0 12px rgba(0,0,0,.15); }
  .check { position: absolute; top: 10px; right: 10px; z-index: 2; width: 30px; height: 30px; border-radius: 50%; padding: 0;
           display: flex; align-items: center; justify-content: center; border: 2px solid rgba(255,255,255,.85);
           background: rgba(0,0,0,.45); color: transparent; backdrop-filter: blur(4px); pointer-events: none; }
  .check.cook { pointer-events: auto; cursor: pointer; }
  .check.on { background: var(--meal-accent); border-color: var(--meal-accent); color: #fff; }
  .check ha-icon { --mdc-icon-size: 18px; }
  .view { position: absolute; bottom: 10px; right: 10px; z-index: 2; width: 32px; height: 32px; border-radius: 50%; padding: 0; cursor: pointer;
          display: flex; align-items: center; justify-content: center; border: none; background: rgba(0,0,0,.55); color: #fff; backdrop-filter: blur(4px); }
  .view ha-icon { --mdc-icon-size: 17px; }
  .tile.picked { border-color: var(--meal-accent); box-shadow: 0 0 0 2px var(--meal-accent), 0 4px 14px rgba(0,0,0,.18); }
  .tile.cooked .tile-text { opacity: .55; }
  .tile.cooked .plate { filter: grayscale(.7) brightness(.8); }
  .cooked-pill { position: absolute; bottom: 10px; right: 10px; z-index: 2; background: var(--meal-accent); border-color: var(--meal-accent); color: #fff; }
  .grid.compact { grid-template-columns: repeat(auto-fill, minmax(min(100%, 200px), 1fr)); gap: 8px; }
  .grid.compact .tile { border-radius: 14px; }
  .grid.compact .tile-main { min-height: 0; }
  .grid.compact .tile-text { padding: 10px 44px 10px 12px; gap: 4px; }
  .grid.compact .pill, .grid.compact .view, .grid.compact .cooked-pill { display: none; }
  .grid.compact .name { font-size: .95rem; }
  .toolbar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 10px; }
  .search-wrap { position: relative; flex: 1 1 220px; }
  .search-wrap ha-icon { position: absolute; left: 12px; top: 50%; transform: translateY(-50%); color: var(--secondary-text-color); pointer-events: none; }
  .search-wrap .search { margin: 0; padding-left: 38px; border-radius: 20px; }
  .chips { display: flex; gap: 6px; }
  .fchip { display: inline-flex; align-items: center; gap: 4px; padding: 7px 12px; border-radius: 18px; cursor: pointer; font-size: .85rem;
           border: 1px solid var(--divider-color, #ccc); background: none; color: var(--primary-text-color); }
  .fchip ha-icon { --mdc-icon-size: 16px; color: var(--meal-accent); }
  .fchip span { opacity: .6; font-size: .8rem; }
  .fchip.on { background: var(--meal-accent); border-color: var(--meal-accent); color: #fff; }
  .fchip.on ha-icon { color: #fff; }
  .star { position: absolute; bottom: 10px; right: 48px; z-index: 2; width: 32px; height: 32px; border-radius: 50%; padding: 0; cursor: pointer;
          display: flex; align-items: center; justify-content: center; border: none; background: rgba(0,0,0,.55); color: #fff; backdrop-filter: blur(4px); }
  .star ha-icon { --mdc-icon-size: 18px; }
  .star.on { color: #ffc83d; }

  /* Slim list: one short row per meal with a small round photo on the left. */
  .grid.list { grid-template-columns: 1fr; gap: 8px; }
  .grid.list .tile { border-radius: 16px; }
  .grid.list .tile-main { min-height: 72px; align-items: center; }
  .grid.list .plate { order: -1; width: auto; padding-left: 8px; }
  .grid.list .plate img, .grid.list .plate ha-icon { width: 56px; height: 56px; margin: 0; box-shadow: none; --mdc-icon-size: 26px; }
  .grid.list .tile-text { padding: 8px 46px 8px 12px; gap: 3px; justify-content: center; }
  .grid.list.picking .tile-text { padding-right: 122px; }
  .grid.list .name { font-size: .98rem; -webkit-line-clamp: 2; }
  .grid.list .pill { font-size: .66rem; padding: 1px 7px; }
  .grid.list .stats { margin-top: 0; gap: 12px; }
  .grid.list .stat { align-items: center; gap: 4px; }
  .grid.list .stat ha-icon { --mdc-icon-size: 15px; margin: 0; }
  .grid.list .stat b, .grid.list .stat small { display: inline; font-size: .8rem; font-weight: 500; }
  .grid.list .stat small, .grid.tiles .stat small { margin-left: 3px; }
  .grid.list .check, .grid.list .star, .grid.list .view { top: 50%; bottom: auto; transform: translateY(-50%); }
  .grid.list .star { right: 84px; }
  .grid.list .view { right: 46px; }

  /* Two-column tiles: photo on top, name underneath. */
  .grid.tiles { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
  .grid.tiles .tile { border-radius: 18px; container-type: inline-size; }
  .grid.tiles .tile-main { flex-direction: column; min-height: 0; height: 100%; }
  .grid.tiles .plate { order: -1; width: 100%; display: block; }
  .grid.tiles .plate img, .grid.tiles .plate ha-icon { width: 100%; height: auto; aspect-ratio: 4 / 3; border-radius: 0; margin: 0; box-shadow: none; }
  .grid.tiles .tile-text { position: static; flex: 1; padding: 9px 12px 12px; gap: 6px; }
  .grid.tiles .name { font-size: .92rem; -webkit-line-clamp: 2; }
  .grid.tiles .pill { position: absolute; top: 8px; left: 8px; z-index: 2; font-size: .66rem; padding: 2px 7px; background: rgba(0,0,0,.65); }
  .grid.tiles .stat { align-items: center; gap: 4px; }
  .grid.tiles .stat ha-icon { --mdc-icon-size: 15px; margin: 0; }
  .grid.tiles .stat b, .grid.tiles .stat small { display: inline; font-size: .8rem; font-weight: 500; }
  .grid.tiles .check { top: 8px; right: 8px; }
  /* Star and recipe buttons sit on the bottom edge of the photo (4:3, so 75% of the tile width). */
  .grid.tiles .star, .grid.tiles .view { top: calc(75cqw - 40px); bottom: auto; }
  .grid.tiles .star { right: 46px; }
  .grid.tiles .view { right: 8px; }
  .grid.compact .star { bottom: auto; top: 10px; right: 46px; width: 28px; height: 28px; }
  .search { width: 100%; box-sizing: border-box; padding: 10px 12px; margin-bottom: 8px; border-radius: 8px; font: inherit;
            border: 1px solid var(--divider-color, #ccc); background: var(--card-background-color, #fff); color: var(--primary-text-color); }
  .actions { display: flex; align-items: center; justify-content: flex-end; gap: 8px; margin-top: 12px; }
  .actions.sticky { z-index: 3; position: sticky; bottom: 0; background: var(--card-background-color, #fff); padding-top: 8px; }
  .count { margin-right: auto; color: var(--secondary-text-color); font-size: .9rem; }
  .btn { display: inline-flex; align-items: center; gap: 6px; padding: 8px 16px; border-radius: 20px; cursor: pointer; font-weight: 500;
         border: 1px solid var(--divider-color, #ccc); background: none; color: var(--meal-accent); }
  .btn.flat { border-color: transparent; }
  .btn.primary { background: var(--meal-accent); border-color: var(--meal-accent); color: var(--text-primary-color, #fff); }
  .btn[disabled] { opacity: .6; cursor: default; }

  .overlay { position: fixed; inset: 0; z-index: 9; background: rgba(0,0,0,.5); display: flex; align-items: center; justify-content: center; padding: 16px; }
  .dialog { position: relative; background: var(--card-background-color, #fff); color: var(--primary-text-color); border-radius: var(--ha-card-border-radius, 12px);
            width: min(860px, 100%); max-height: 92vh; overflow-y: auto; box-shadow: 0 10px 40px rgba(0,0,0,.35); }
  .close { position: absolute; top: 8px; right: 8px; background: var(--card-background-color, #fff); z-index: 1; }
  .hero { width: 100%; max-height: 280px; object-fit: cover; display: block; }
  .dialog-body { padding: 20px 24px 24px; }
  h2 { margin: 0 32px 6px 0; font-size: 1.5rem; font-weight: 500; }
  h3 { margin: 0 0 10px; font-size: 1.05rem; font-weight: 600; }
  .desc { margin: 0 0 10px; color: var(--secondary-text-color); }
  .dmeta { display: flex; flex-wrap: wrap; gap: 16px; align-items: center; font-size: .9rem; margin-bottom: 8px; }
  .dmeta ha-icon { margin-right: 4px; vertical-align: -3px; color: var(--meal-accent); }
  .mini { border: 1px solid var(--divider-color, #ccc); background: none; border-radius: 50%; width: 24px; height: 24px; cursor: pointer; line-height: 1; margin: 0 4px; }
  .tags { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 8px; }
  .cols { display: grid; grid-template-columns: minmax(220px, 1fr) 2fr; gap: 28px; margin-top: 16px; }
  @media (max-width: 640px) { .cols { grid-template-columns: 1fr; } }
  ul.ingredients, ol.steps { list-style: none; margin: 0; padding: 0; }
  ul.ingredients li { display: flex; gap: 10px; align-items: flex-start; padding: 6px 0; cursor: pointer; border-bottom: 1px dashed var(--divider-color, rgba(127,127,127,.2)); }
  .cbox { width: 16px; height: 16px; border: 2px solid var(--meal-accent); border-radius: 4px; flex: none; margin-top: 2px; }
  li.done .cbox { background: var(--meal-accent); }
  ul.ingredients li.done span:last-child { text-decoration: line-through; color: var(--secondary-text-color); }
  ol.steps li { display: flex; gap: 12px; padding: 8px 0; cursor: pointer; }
  ol.steps li p { margin: 2px 0 0; line-height: 1.5; }
  ol.steps li img { max-width: 100%; border-radius: 8px; margin-top: 6px; }
  .num { width: 28px; height: 28px; flex: none; border-radius: 50%; background: var(--meal-accent); color: var(--text-primary-color, #fff); display: flex; align-items: center; justify-content: center; font-weight: 600; font-size: .9rem; }
  ol.steps li.done { opacity: .45; }
  ol.steps li.done .num { background: var(--secondary-text-color); }
  .source { margin-top: 18px; font-size: .8rem; color: var(--secondary-text-color); }
`;

if (!customElements.get("meal-plan-card")) {
  customElements.define("meal-plan-card", MealPlanCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "meal-plan-card",
    name: "Meal Plan Card",
    description: "This week's meals with ingredients and instructions; tick next week's meals after the weekly reset.",
    preview: true,
  });
  console.info(`%c MEAL-PLAN-CARD %c v${CARD_VERSION} `, "background:#ff9800;color:#000;font-weight:700", "");
}
