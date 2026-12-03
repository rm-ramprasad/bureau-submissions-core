// Customers pages (owner 2026-12-03): the customer tables, read-only. customers.html searches the sanctions;
// customer.html shows one with its holders, lists, loan accounts and change history. Corrections are uploaded.
const KIND_LABELS = { INDIVIDUAL: "Person (consumer)", ENTITY: "Business (commercial)" };
const HOLDER_LIST_LABELS = { identifiers: "IDs", phones: "Phones", emails: "Emails", addresses: "Addresses" };
const SANCTION_LIST_LABELS = { guarantors: "Guarantors", relationships: "Related parties", securities: "Security",
                               cheques: "Dishonoured cheques" };
const ENTITY_LABELS = { dm_sanction: "Sanction", dm_sanction_account: "Loan account", dm_sanction_holder: "Holders",
                        dm_sanction_identifier: "IDs", dm_sanction_phone: "Phones", dm_sanction_email: "Emails",
                        dm_sanction_address: "Addresses", dm_sanction_guarantor: "Guarantors",
                        dm_sanction_relationship: "Related parties", dm_sanction_security: "Security",
                        dm_sanction_cheque: "Dishonoured cheques" };
const BOOKKEEPING = new Set(["is_active", "first_load_id", "last_load_id", "updated_at", "account_id", "seq",
                             "holder_seq", "party_kind"]);

// The filled fields of a row, as [label, value] pairs (empty fields are left out).
const facts = (row) => Object.entries(row || {})
  .filter(([k, v]) => !BOOKKEEPING.has(k) && v !== null && v !== "" && k !== "sanction_reference_number")
  .map(([k, v]) => [F.title(k), typeof v === "boolean" ? (v ? "Yes" : "No") : String(v)]);

document.addEventListener("alpine:init", () => {
  Alpine.data("customersPage", () => ({
    data: null,
    q: F.param("q") || "",
    kind: F.param("kind") || "",
    busy: false,
    kinds: [{ value: "", label: "All" }, { value: "INDIVIDUAL", label: "Consumer" }, { value: "ENTITY", label: "Commercial" }],

    init() { this.search(Number(F.param("page")) || 1); },
    kindLabel: (k) => KIND_LABELS[k] || k,
    pages() { return this.data ? Math.max(1, Math.ceil(this.data.total / this.data.page_size)) : 1; },
    heading() {
      if (!this.data) return "Customer records";
      return `${F.num(this.data.total)} customer record${this.data.total === 1 ? "" : "s"}${this.data.q ? " found" : ""}`;
    },

    async search(page) {
      this.busy = true;
      try {
        this.data = await Api.get("/customers", { tenant_id: this.$store.app.tenant || "", q: this.q.trim(),
                                                 kind: this.kind, page });
        history.replaceState(null, "", F.url("customers.html", { q: this.q.trim(), kind: this.kind,
                                                                 page: page > 1 ? page : "" }));
      } catch (e) { App.error(e); } finally { this.busy = false; }
    },
  }));

  Alpine.data("customerPage", () => ({
    d: null,
    hist: null,
    tab: "record",
    facts,

    async init() {
      try {
        this.d = await Api.get(`/customers/${F.param("id")}`, { tenant_id: this.$store.app.tenant || "" });
      } catch (e) { App.error(e); }
    },
    async showHistory() {
      this.tab = "history";
      if (this.hist) return;
      try {
        this.hist = await Api.get(`/customers/${F.param("id")}/history`, { tenant_id: this.$store.app.tenant || "" });
      } catch (e) { App.error(e); }
    },

    kindLabel: (k) => KIND_LABELS[k] || k,
    entityLabel: (e) => ENTITY_LABELS[e] || e,
    holderListLabel: (n) => HOLDER_LIST_LABELS[n] || n,
    sanctionListLabel: (n) => SANCTION_LIST_LABELS[n] || n,
    // holder 0 is the borrower; 1, 2, ... are the co-borrowers and guarantors (dm_sanction_holder)
    people() {
      if (!this.d) return [];
      const borrower = { holder_seq: 0, role: "BORROWER", title: "Borrower", row: this.d.sanction };
      const others = this.d.holders.map((h) => ({ holder_seq: h.holder_seq, role: h.role,
                                                  title: `${F.title(h.role)} ${h.holder_seq}`, row: h }));
      return [borrower, ...others];
    },
    listOf(name, seq) { return (this.d?.holder_lists[name] || []).filter((r) => r.holder_seq === seq); },
    filledLists() { return Object.entries(this.d?.lists || {}).filter(([, rows]) => rows.length); },
    upload(id, uploads) {
      const u = (uploads || this.d?.uploads || {})[String(id)];
      return u ? `${u.file_name} (upload ${id}, ${F.dt(u.loaded_at)})` : `upload ${id} (no longer listed)`;
    },
    // a replaced list is logged as one change, rows "a | b | c" joined by "; ": one row per line
    value(change, side) {
      const v = change[side];
      if (v === null || v === undefined) return "—";
      if (change.field !== "*list*") return v;
      if (v === "") return "(none)";
      return v.split("; ").map((row) => row.split(" | ").filter((x) => x.trim() !== "").join(" · ")).join("\n");
    },
    fieldLabel(change) { return change.field === "*list*" ? "whole list replaced" : F.title(change.field); },
  }));
});
