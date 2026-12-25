// Sanctioned, not disbursed (LOS L2-4): approved commercial sanctions with no loan account in the LMS yet.
document.addEventListener("alpine:init", () => {
  Alpine.data("notDisbursedPage", () => ({
    data: null,
    off: false,
    async init() {
      try {
        this.data = await Api.get("/los/not-disbursed");
      } catch (e) { if (e.status === 404) this.off = true; else App.error(e); }
    },
  }));
});
