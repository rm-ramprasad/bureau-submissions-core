// Upload details page (owner 2026-11-12): how one upload was processed: loading, data-quality issues, what the save
// into the customer tables did and left out. Every list downloads as CSV (made here, from what the page shows).
const UPLOAD_STAGES = { RECEIVED: "Waiting to start", LOADING: "Loading the sheets", CHECKING: "Checking the data",
                        SAVING: "Saving in the customer tables", WAITING: "Waiting for confirmation" };
// Review before saving (owner 2026-12-01): a checked upload of a type on the customer tables waits here; the uploader
// confirms (saved as shown) or discards. It is reviewed only in the tab that uploaded it, straight after the upload:
// leaving the page (or opening it anywhere else) discards it.
const ENTITY_LABELS = { dm_sanction: "Customer", dm_sanction_account: "Loan account", dm_sanction_holder: "Holders",
  dm_sanction_identifier: "IDs", dm_sanction_phone: "Phones", dm_sanction_email: "E-mails",
  dm_sanction_address: "Addresses", dm_sanction_guarantor: "Guarantors", dm_sanction_relationship: "Related parties",
  dm_sanction_security: "Securities", dm_sanction_cheque: "Cheque dishonours",
  dm_sanction_nesl_security: "NeSL securities" };
const REVIEW_KEY = (id) => `upload-review-${id}`;
const ITEM_TITLES = { NO_BORROWER: "Account not saved: no borrower", LISTED_TWICE: "Listed twice, first used",
                      MANY_CLEARED: "Many values cleared", SAVE_FAILED: "Save failed" };

document.addEventListener("alpine:init", () => {
  Alpine.data("uploadPage", () => ({
    u: null,
    severity: "",
    timer: null,
    preview: null,
    preparing: false,       // the preview is being worked out
    qualityLoading: false,  // the warnings (Data quality checks) are still being worked out          // {counts, changes, changes_total, warnings, items} while waiting for confirmation
    dqTab: 0,               // Data quality warnings: one check at a time (owner 2026-12-22)
    pageTab: "",            // the page's sections, one tab each (owner 2026-12-22); "" = the first shown
    marker: "",
    token: null,
    deciding: false,
    reviewNote: "",

    init() {
      this.load();
      window.addEventListener("beforeunload", (e) => { if (this.reviewing()) { e.preventDefault(); e.returnValue = ""; } });
      window.addEventListener("pagehide", () => {
        if (this.reviewing()) Api.leave(`/uploads/${this.u.load_id}/discard`, { left: true }, this.token);
      });
    },

    waiting() { return this.u && this.u.stage === "WAITING"; },
    // The sections under the top panel, one tab each, only those that apply: while reviewing the preview's warnings,
    // changes and new records; after saving what the save left out; the upload checks' issues when there are any.
    pageTabs() {
      const p = this.waiting() ? this.preview : null;
      const tabs = [];
      if (p?.quality) tabs.push({ id: "warnings", label: "Warnings", count: p.quality.total, tone: "b-WARN" });
      else if (p && this.qualityLoading) tabs.push({ id: "warnings", label: "Warnings", count: "…", tone: "b-PENDING" });
      if (p) {
        tabs.push({ id: "changes", label: "Changes", count: this.edits().length, tone: "b-PENDING" });
        tabs.push({ id: "new", label: "New records",
                    count: this.added("dm_sanction").length + this.added("dm_sanction_account").length, tone: "b-PENDING" });
      }
      if ((this.u?.save_items || []).length)
        tabs.push({ id: "notsaved", label: "Not saved", count: this.u.save_items.length, tone: "b-FAILED" });
      if ((this.u?.all_issues || []).length)
        tabs.push({ id: "issues", label: "Upload issues", count: this.u.all_issues.length,
                    tone: this.u.dq_errors ? "b-FAILED" : "b-WARN" });
      return tabs;
    },
    currentTab() {
      const tabs = this.pageTabs();
      return tabs.some((t) => t.id === this.pageTab) ? this.pageTab : (tabs[0]?.id || "");
    },
    reviewing() { return this.waiting() && this.preview && !this.deciding; },
    entity(e) { return ENTITY_LABELS[e] || e; },
    added(kind) { return (this.preview?.changes || []).filter((c) => c.kind === "ADDED" && c.entity === kind); },
    edits() { return (this.preview?.changes || []).filter((c) => c.kind !== "ADDED"); },
    listRow(r) {
      return Object.entries(r).filter(([k, v]) => !["seq", "holder_seq"].includes(k) && v !== null && v !== "")
        .map(([k, v]) => `${k}: ${v}`).join(", ");
    },

    async startReview() {
      const id = this.u.load_id;
      let ours = false;
      try { ours = sessionStorage.getItem(REVIEW_KEY(id)) === "1"; } catch (e) { /* no storage: not ours */ }
      if (!ours) {   // not straight after uploading it in this tab: it cannot be reviewed later
        try { await Api.post(`/uploads/${id}/discard`, { left: true }); } catch (e) { /* someone else's: they decide */ }
        this.reviewNote = "This upload was not confirmed straight after it was uploaded, so it was discarded. "
          + "Upload the workbook again to review and save it.";
        return this.load(false);
      }
      try {
        this.token = await Auth.token();
        setInterval(async () => { try { this.token = await Auth.token(); } catch (e) { /* keep the last one */ } },
                    5 * 60 * 1000);   // fresh for the discard sent when the page is left
        this.preparing = true;
        const args = { tenant_id: this.$store.app.tenant || "" };
        // The warnings take longer (a trial save): asked for at the same time, shown when ready (owner 2026-12-22).
        this.qualityLoading = true;
        Api.get(`/uploads/${id}/preview/quality`, args).then((q) => {
          if (!this.preview) return;
          this.preview = { ...this.preview, quality: q.quality };
          this.dqTab = Math.max(0, (q.quality?.checks || []).findIndex((c) => c.count));
        }).catch((e) => App.error(e)).finally(() => { this.qualityLoading = false; });
        const out = await Api.get(`/uploads/${id}/preview`, args);
        this.preview = out.preview;
        this.marker = out.marker;
      } catch (e) { App.error(e); } finally { this.preparing = false; }
    },

    async decide(action) {
      if (action === "discard" && !confirm("Discard this upload? Nothing will be saved.")) return;
      this.deciding = true;
      try {
        const out = await Api.post(`/uploads/${this.u.load_id}/${action}`,
                                   action === "confirm" ? { marker: this.marker } : {});
        try { sessionStorage.removeItem(REVIEW_KEY(this.u.load_id)); } catch (e) { /* fine */ }
        App.flash(out.message, out.ok === false ? "error" : undefined);
        this.preview = null;
        await this.load(false);
      } catch (e) {
        App.error(e);
        if (e.status === 409 && action === "confirm") { this.preview = null; await this.startReview(); }
      } finally { this.deciding = false; }
    },

    id() { return new URLSearchParams(location.search).get("id"); },
    running() { return this.u && this.u.stage && !["DONE", "WAITING"].includes(this.u.stage); },
    stageText() { return UPLOAD_STAGES[this.u.stage] || this.u.stage; },
    itemTitle(code) { return ITEM_TITLES[code] || code; },
    issues() { return (this.u.all_issues || []).filter((i) => !this.severity || i.severity === this.severity); },
    rowCounts() {
      const c = this.u.row_counts || {};
      return Object.entries(c).map(([sheet, n]) => `${sheet} ${F.num(n)}`).join(", ");
    },

    async load(review = true) {
      try {
        const out = await Api.get(`/uploads/${this.id()}`, { details: 1, tenant_id: this.$store.app.tenant || "" });
        this.u = out.upload;
        clearTimeout(this.timer);
        if (this.waiting()) { if (review && !this.preview) await this.startReview(); }
        else if (this.running()) this.timer = setTimeout(() => this.load(), 3000);
      } catch (e) { App.error(e); }
    },

    csv(which) {
      const rows = which === "save"
        ? [["what", "sanction_reference_number", "account_number", "details"],
           ...this.u.save_items.map((i) => [this.itemTitle(i.code), i.sanction_reference_number, i.account_number,
                                            i.message])]
        : [["severity", "check", "sheet", "row", "column", "message"],
           ...this.issues().map((i) => [i.severity, i.code, i.sheet, i.source_row, i.column_name, i.message])];
      const text = rows.map((r) => r.map((v) => `"${String(v ?? "").replace(/"/g, '""')}"`).join(",")).join("\r\n");
      const link = document.createElement("a");
      link.href = URL.createObjectURL(new Blob(["﻿" + text], { type: "text/csv" }));
      link.download = `upload-${this.u.load_id}-${which === "save" ? "not-saved" : "issues"}.csv`;
      link.click();
      URL.revokeObjectURL(link.href);
    },
  }));
});
