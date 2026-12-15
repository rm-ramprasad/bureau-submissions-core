// File structure (?request=<id>): a generated Commercial file read back by the API (GET /requests/<id>/structure),
// one row per borrower set with its checks. Opened from Summary, next to view, on the request's Files table.
document.addEventListener("alpine:init", () => {
  Alpine.data("structurePage", () => ({
    request: new URLSearchParams(location.search).get("request"),
    s: null,
    loading: false,
    onlyIssues: false,
    query: "",
    labels: {},              // tudf-labels.json COMMERCIAL.segments: field names (kept equal to layout.yaml by CI)
    open: {},

    async init() {
      if (!this.request) return;
      this.loading = true;
      try {
        fetch("tudf-labels.json", { cache: "no-store" }).then((r) => r.json())
          .then((all) => { this.labels = all.COMMERCIAL.segments; }).catch(() => {});
        this.s = await Api.get(`/requests/${encodeURIComponent(this.request)}/structure`, { tenant: App.store().tenant });
        this.onlyIssues = this.s.rows.some((r) => r.issues.length);
      } catch (e) { App.error(e); } finally { this.loading = false; }
    },

    diffOf(r, issue) { return (r.differences || []).find((d) => d.issue === issue); },
    toggle(set, n) { this.open = { ...this.open, [`${set}:${n}`]: !this.open[`${set}:${n}`] }; },
    isOpen(set, n) { return !!this.open[`${set}:${n}`]; },
    fieldName(segment, n) { return this.labels[segment]?.fields?.[String(n)]?.name || ""; },
    lineTitle(d, ln) {
      if (!ln.other_line) return `${d.segment} line ${ln.this_line}: only in this set (no matching line in set ${d.other_set})`;
      if (!ln.this_line) return `${d.segment} line ${ln.other_line} of set ${d.other_set}: missing from this set`;
      return `${d.segment} line ${ln.other_line} (set ${d.other_set}) vs line ${ln.this_line} (this set)`;
    },

    shown() {
      const q = this.query.trim().toUpperCase();
      return this.s.rows.filter((r) => (!this.onlyIssues || r.issues.length)
        && (!q || [r.account, r.sanction, r.borrower, r.pan].some((v) => String(v || "").toUpperCase().includes(q))));
    },
  }));
});
