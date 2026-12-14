// File structure (?request=<id>): a generated Commercial file read back by the API (GET /requests/<id>/structure),
// one row per borrower set with its checks. Opened from Summary, next to view, on the request's Files table.
document.addEventListener("alpine:init", () => {
  Alpine.data("structurePage", () => ({
    request: new URLSearchParams(location.search).get("request"),
    s: null,
    loading: false,
    onlyIssues: false,
    query: "",

    async init() {
      if (!this.request) return;
      this.loading = true;
      try {
        this.s = await Api.get(`/requests/${encodeURIComponent(this.request)}/structure`, { tenant: App.store().tenant });
        this.onlyIssues = this.s.rows.some((r) => r.issues.length);
      } catch (e) { App.error(e); } finally { this.loading = false; }
    },

    shown() {
      const q = this.query.trim().toUpperCase();
      return this.s.rows.filter((r) => (!this.onlyIssues || r.issues.length)
        && (!q || [r.account, r.sanction, r.borrower, r.pan].some((v) => String(v || "").toUpperCase().includes(q))));
    },
  }));
});
