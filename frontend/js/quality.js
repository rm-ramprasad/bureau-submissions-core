// Data quality (owner 2026-12-14): the upload's findings (GET /data-quality), warnings for the operations team.
// Same borrower ("borrower" checks): one card per PAN, a column per sanction, a row per field that differs.
// Per-sanction checks ("sanction"): one table row per finding.
document.addEventListener("alpine:init", () => {
  Alpine.data("qualityPage", () => ({
    checks: [],
    tab: 0,  // one check at a time (owner 2026-12-22): the first with findings opens
    loading: false,
    query: "",

    async init() {
      this.loading = true;
      try {
        const data = await Api.get("/data-quality", { tenant: App.store().tenant, type: F.param("type") || "COMMERCIAL" });
        this.checks = data.checks;
        this.tab = Math.max(0, this.checks.findIndex((c) => c.count));
      } catch (e) { App.error(e); } finally { this.loading = false; }
    },

    shown(c) {
      const q = this.query.trim().toUpperCase();
      const keys = (f) => c.kind === "sanction" ? [f.name, f.reference, f.value]
        : [f.pan, f.name, ...f.sanctions.map((x) => x.reference)];
      return c.findings.filter((f) => !q || keys(f)
        .some((v) => String(v || "").toUpperCase().includes(q)));
    },
    has(d, x) { return Object.prototype.hasOwnProperty.call(d.values, String(x.sanction_id)); },
    cell(d, x) {
      if (!this.has(d, x)) return "— (no such address type)";
      return d.values[String(x.sanction_id)] || "(blank)";
    },
    // the first sanction that has the value is the reference; a value that differs from it is marked
    cellClass(f, d, x, k) {
      if (!this.has(d, x)) return "muted";
      const first = f.sanctions.find((y) => this.has(d, y));
      if (!first || first.sanction_id === x.sanction_id) return "";
      return d.values[String(x.sanction_id)] === d.values[String(first.sanction_id)] ? "" : "dq-differs";
    },
  }));
});
