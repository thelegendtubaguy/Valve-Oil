// QIDI Box load/unload motion section, rendered at the end of the Box Config view of QIDI's bundled
// Fluidd v1.30.5 (/home/qidi/fluidd/assets/index-DlFvHGAh.js). fluidd_box_filaments.py inserts this file
// verbatim into the bundle's module scope, so it may use that bundle's minified Vuetify components:
// F VDivider, xe VCardText, Oe VBtn, ce VTextField, Y VRow, k VCol. Do not declare local names
// that shadow them. The section reads printer.vo_box_motion and edits only through VO_BOX_MOTION.
const VoBoxMotion = (() => {
  // The settings' names; any other setting the module publishes shows its own name.
  const LABELS = {
    hub_speed: "Hub push speed",
    hub_accel: "Hub push accel",
    fast_length: "Fast length",
    fast_speed: "Fast speed",
    approach_speed: "Approach speed",
    load_accel: "Load accel",
    unload_extruder_length: "Extruder retract",
    unload_speed: "Unload speed",
    unload_accel: "Unload accel",
    park_length: "Park length",
    park_speed: "Park speed",
    park_accel: "Park accel",
    feed_speed: "Feed speed",
    feed_length: "Feed length"
  };
  const UNAVAILABLE = "Box motion settings unavailable";
  const isSet = value => value !== null && value !== undefined;
  const slotNumber = key => {
    const match = /^slot(\d+)$/.exec(key);
    return match ? parseInt(match[1], 10) : null;
  };
  // Same labels as the Box card: Box 1 slots are 1A-1D, Box 2 slots 2A-2D, and so on.
  const slotLabel = n => Math.floor(n / 4) + 1 + String.fromCharCode((n % 4) + 65);

  return {
    name: "VoBoxMotion",
    data: () => ({ open: null, drafts: {}, errors: {}, pending: false, failed: false }),
    computed: {
      motion() {
        const value = this.$store.state.printer.printer.vo_box_motion;
        return value && typeof value === "object" ? value : null;
      },
      active() {
        const s = this.motion;
        return !!(s && s.fields && s.settings && s.effective && s.defaults && s.limits);
      },
      slotKeys() {
        const slots = (this.motion && this.motion.slots) || {};
        return Object.keys(slots)
          .filter(key => slotNumber(key) !== null && slots[key])
          .sort((a, b) => slotNumber(a) - slotNumber(b));
      },
      printing() {
        const stats = this.$store.state.printer.printer.print_stats;
        const state = String((stats && stats.state) || "").toLowerCase();
        return state === "printing" || state === "paused";
      },
      // Live subscribed status only: Fluidd's cached server info and QIDI's Box flags can lag behind.
      klippyReady() {
        const webhooks = this.$store.state.printer.printer.webhooks;
        return !webhooks || !webhooks.state || webhooks.state === "ready";
      },
      locked() {
        return this.pending || this.printing || !this.klippyReady;
      }
    },
    errorCaptured(error) {
      console.error("[Valve Oil] Box motion section failed", error);
      this.failed = true;
      return false;
    },
    methods: {
      limitText(key) {
        const limit = this.motion.limits[key];
        return limit ? limit.min + "–" + limit.max + " " + (limit.unit || "") : "";
      },
      invalid(key, raw) {
        const value = String(isSet(raw) ? raw : "").trim();
        const limit = this.motion.limits[key];
        if (value === "" || !limit) return false;
        const number = Number(value);
        return !/^\d+$/.test(value) || number < limit.min || number > limit.max;
      },
      // Status publishes an unusable saved value as its repr string, or as an out-of-range number.
      badSaved(key, value) {
        return isSet(value) && (typeof value !== "number" || this.invalid(key, value));
      },
      // Changed parameters only; a cleared field, or an untouched unusable saved value, is unset with the scope's clear word.
      changes(scope) {
        const drafts = this.drafts[scope] || {};
        const current = scope === "global" ? this.motion.settings : (this.motion.slots[scope] || {}).settings || {};
        const clear = scope === "global" ? "default" : "global";
        const params = [];
        let invalid = false;
        for (const key of this.motion.fields) {
          if (!(key in drafts)) {
            this.badSaved(key, current[key]) && params.push(key.toUpperCase() + "=" + clear);
            continue;
          }
          const value = String(isSet(drafts[key]) ? drafts[key] : "").trim();
          if (this.invalid(key, value)) invalid = true;
          else if (value === "") isSet(current[key]) && params.push(key.toUpperCase() + "=" + clear);
          else if (Number(value) !== current[key]) params.push(key.toUpperCase() + "=" + Number(value));
        }
        return invalid ? null : params;
      },
      setDraft(scope, key, value) {
        this.$set(this.drafts, scope, { ...(this.drafts[scope] || {}), [key]: value });
      },
      clearScope(scope) {
        this.$delete(this.drafts, scope);
        this.$delete(this.errors, scope);
      },
      async confirm(message) {
        if (typeof this.$confirm === "function") {
          return await this.$confirm(message, { title: "Load/unload motion", color: "card-heading", icon: "$error" });
        }
        return window.confirm(message);
      },
      // HTTP returns a refused command's reason, which the websocket helper only sends to the console.
      async run(scope, script, message) {
        if (this.locked || (message && !(await this.confirm(message)))) return;
        this.pending = true;
        this.$delete(this.errors, scope);
        try {
          await this.$httpClient.post("/printer/gcode/script", { script });
          this.$delete(this.drafts, scope);
        } catch (error) {
          const data = error && error.response && error.response.data;
          const reason = data && data.error && data.error.message;
          this.$set(this.errors, scope, reason || (error && error.message) || String(error));
        } finally {
          this.pending = false;
        }
      },
      apply(scope) {
        const params = this.changes(scope);
        if (!params || !params.length) return;
        const target = scope === "global" ? "" : " SLOT=" + slotNumber(scope);
        this.run(scope, "VO_BOX_MOTION" + target + " " + params.join(" "));
      },
      toggle(key) {
        if (this.open) this.clearScope(this.open);
        this.open = this.open === key ? null : key;
      },

      renderFields(h, scope, values, placeholder) {
        const drafts = this.drafts[scope] || {};
        return h(Y, { props: { dense: true } }, this.motion.fields.map(key => {
          const saved = values[key];
          const bad = !(key in drafts) && this.badSaved(key, saved);
          const value = key in drafts ? drafts[key] : isSet(saved) && !bad ? String(saved) : "";
          return h(k, { key, props: { cols: 6, sm: 3 } }, [
            h(ce, {
              props: {
                value,
                label: LABELS[key] || key,
                placeholder: String(placeholder(key)),
                persistentPlaceholder: true,
                hint: this.limitText(key),
                rules: [v => !this.invalid(key, v) || "Whole number " + this.limitText(key)],
                type: "number",
                outlined: true,
                dense: true,
                hideDetails: "auto",
                errorMessages: bad ? "Saved value " + saved + " is invalid; Apply clears it" : undefined,
                disabled: this.locked
              },
              on: { input: v => this.setDraft(scope, key, v) }
            })
          ]);
        }));
      },
      renderButton(h, label, click, options) {
        const opts = options || {};
        return h(Oe, {
          staticClass: "ml-2",
          props: { small: true, text: !opts.primary, color: opts.primary ? "primary" : undefined, disabled: this.locked || !!opts.disabled },
          on: { click }
        }, [label]);
      },
      renderActions(h, scope, buttons) {
        const params = this.changes(scope);
        const error = this.errors[scope];
        return [
          error ? h("div", { staticClass: "error--text text-body-2 mt-1", attrs: { role: "alert" } }, [error]) : null,
          h("div", { staticClass: "d-flex flex-wrap justify-end mt-1" }, [
            ...buttons,
            this.renderButton(h, "Apply", () => this.apply(scope), { primary: true, disabled: !params || !params.length })
          ])
        ];
      },
      renderValue(h, text, overridden) {
        return overridden
          ? h("span", { staticClass: "primary--text font-weight-bold", attrs: { title: "Slot override" } }, [text + "*"])
          : h("span", [text]);
      },
      renderSlot(h, key) {
        const slot = this.motion.slots[key];
        const overrides = slot.settings || {};
        const values = slot.effective || {};
        const n = slotNumber(key);
        const v = setting => this.renderValue(h, isSet(values[setting]) ? String(values[setting]) : "?", isSet(overrides[setting]));
        const isOpen = this.open === key;
        return h("div", { key, staticClass: "py-2" }, [
          h("div", { staticClass: "d-flex align-center flex-wrap" }, [
            h("span", { staticClass: "font-weight-bold mr-1", style: { minWidth: "2em" } }, [slotLabel(n)]),
            h("span", { staticClass: "flex-grow-1" }),
            h(Oe, { props: { xSmall: true, text: true }, on: { click: () => this.toggle(key) } }, [isOpen ? "Close" : "Edit"])
          ]),
          h("div", { staticClass: "text-body-2" }, [
            "Load ", v("fast_length"), " mm @ ", v("fast_speed"), " → ", v("approach_speed"), " mm/s, accel ",
            v("load_accel"), "; unload ", v("unload_speed"), " mm/s, accel ", v("unload_accel")
          ]),
          isOpen
            ? h("div", { staticClass: "mt-2" }, [
                h("div", { staticClass: "text-caption text--secondary mb-2" }, ["Blank fields follow the global setting."]),
                this.renderFields(h, key, overrides, setting => this.motion.effective[setting]),
                ...this.renderActions(h, key, [
                  this.renderButton(h, "Reset slot", () =>
                    this.run(key, "VO_BOX_MOTION SLOT=" + n + " RESET=1", "Clear every override for slot " + slotLabel(n) + "?"))
                ])
              ])
            : null
        ]);
      },
      renderBody(h) {
        const s = this.motion;
        const title = h("div", { staticClass: "text-subtitle-1" }, ["Load/unload motion"]);
        if (this.failed || !this.active) {
          return [title, h("div", { staticClass: "text-body-2 text--secondary" }, [UNAVAILABLE])];
        }
        return [
          title,
          ...(s.problems || []).map(note => h("div", { staticClass: "warning--text text-caption" }, [note])),
          this.locked && !this.pending
            ? h("div", { staticClass: "text-caption text--secondary" }, ["Editing is unavailable while printing."])
            : null,
          h("div", { staticClass: "text-caption text--secondary mt-2 mb-2" }, ["All slots. Blank fields use the default."]),
          this.renderFields(h, "global", s.settings, key => s.defaults[key]),
          ...this.renderActions(h, "global", [
            this.renderButton(h, "Reset", () =>
              this.run("global", "VO_BOX_MOTION RESET=1", "Reset all Box motion settings and every slot override to the defaults?"))
          ]),
          h(F, { staticClass: "mt-2" }),
          ...this.slotKeys.map((key, i) => [i ? h(F) : null, this.renderSlot(h, key)]).flat()
        ];
      }
    },
    render(h) {
      let body;
      try {
        body = this.renderBody(h);
      } catch (error) {
        console.error("[Valve Oil] Box motion section failed", error);
        body = [h("div", { staticClass: "text-body-2 text--secondary" }, [UNAVAILABLE])];
      }
      return h("div", { staticClass: "vo-box-motion" }, [h(F), h(xe, { staticClass: "pt-3" }, body)]);
    }
  };
})();
