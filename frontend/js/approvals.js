// Approvals (LOS L1-5): credit checkers approve or send back the changes credit makers proposed; makers see their
// own changes and can withdraw an open one. The rules (never your own change, reload on a stale request) are the
// server's: the page only shows its answers.
const PARTS = { dm_sanction_holder: "Holders", dm_sanction_identifier: "IDs", dm_sanction_phone: "Phones",
                dm_sanction_email: "Emails", dm_sanction_address: "Addresses", dm_sanction_guarantor: "Guarantors",
                dm_sanction_relationship: "Related parties", dm_sanction_security: "Security",
                dm_sanction_cheque: "Dishonoured cheques", dm_sanction_nesl_security: "NeSL securities" };
const KINDS = { CHANGE: "Change", CANCEL: "Cancellation", NEW: "New sanction" };
const STATES = { PENDING: "Waiting", APPROVED: "Approved", REJECTED: "Sent back", WITHDRAWN: "Withdrawn" };
const STATE_BADGES = { PENDING: "b-PENDING", APPROVED: "b-SUCCEEDED", REJECTED: "b-FAILED", WITHDRAWN: "" };
const shown = (v) => (v === null || v === undefined || v === "" ? "—" : String(v));
const rowKey = (r) => `${r.holder_seq ?? ""}/${r.seq ?? ""}`;

document.addEventListener("alpine:init", () => {
  Alpine.data("approvalsPage", () => ({
    view: F.param("view") === "mine" ? "mine" : "queue",
    list: null,
    d: null,
    off: false,
    busy: false,
    comment: "",
    conflict: "",

    async init() {
      await this.load();
      if (F.param("id")) await this.open(Number(F.param("id")));
    },
    async load() {
      try {
        const query = this.view === "mine" ? { mine: 1 } : { state: "PENDING" };
        this.list = (await Api.get("/los/changes", query)).requests;
        if (this.view === "queue") this.$store.app.losPending = this.list.length;
      } catch (e) { if (e.status === 404) this.off = true; else App.error(e); }
    },
    async show(view) { this.view = view; this.d = null; await this.load(); },
    async open(id) {
      try {
        this.d = await Api.get(`/los/changes/${id}`);
        this.comment = ""; this.conflict = "";
      } catch (e) { App.error(e); }
    },

    roles() { return this.$store.app.user?.roles || []; },
    me() { return this.$store.app.user?.username || ""; },
    isMine() { return !!this.d && this.d.maker.toLowerCase() === this.me().toLowerCase(); },
    isChecker() { return this.roles().includes("CREDIT_CHECKER"); },
    canCheck() { return this.isChecker() && !this.isMine(); },
    kindLabel: (k) => KINDS[k] || k,
    stateLabel: (s) => STATES[s] || s,
    stateBadge: (s) => STATE_BADGES[s] || "",

    // every changed value as a line: borrower fields, then list rows added, removed or changed
    rows() {
      if (!this.d) return [];
      const c = this.d.changes, out = [];
      for (const [field, v] of Object.entries(c.sanction || {})) {
        out.push({ part: "Borrower", row: "", field: F.title(field), was: shown(v.old), becomes: shown(v.new) });
      }
      for (const [table, v] of Object.entries(c.lists || {})) {
        const part = PARTS[table] || F.title(table);
        const old = new Map(v.old.map((r) => [rowKey(r), r])), now = new Map(v.new.map((r) => [rowKey(r), r]));
        for (const [k, r] of now) {
          const before = old.get(k) || {};
          for (const [field, value] of Object.entries(r)) {
            if (field === "seq" || field === "holder_seq") continue;
            if (String(before[field] ?? "") === String(value ?? "")) continue;
            out.push({ part, row: old.has(k) ? `row ${r.seq}` : `new row ${r.seq}`, field: F.title(field),
                       was: shown(before[field]), becomes: shown(value) });
          }
        }
        for (const [k, r] of old) {
          if (!now.has(k)) out.push({ part, row: `row ${r.seq}`, field: "(whole row)", was: "present", becomes: "removed" });
        }
      }
      return out;
    },

    async decide(action) {
      if (action === "withdraw" && !confirm("Withdraw this change?")) return;
      this.busy = true; this.conflict = "";
      try {
        const body = action === "reject" ? { reason: this.comment } : action === "approve" ? { comment: this.comment } : {};
        const out = await Api.post(`/los/changes/${this.d.change_request_id}/${action}`, body);
        App.flash(out.message);
        const id = this.d.change_request_id;
        await this.load();
        await this.open(id);
      } catch (e) {
        if (e.status === 409) this.conflict = `${e.message} Open the sanction to see the saved values, then approve or send it back.`;
        else App.error(e);
      } finally { this.busy = false; }
    },
  }));
});
