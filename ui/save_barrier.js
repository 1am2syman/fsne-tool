/* Named save boundaries used by Quit and Update. Each editor owns its validation. */
(() => {
  const editors = new Map();
  window.FSNESaves = {
    register(name, flush) { editors.set(name, flush); },
    async flush({except: excluded} = {}) {
      document.activeElement?.blur?.();
      for (const [name, flush] of editors) if (name !== excluded) await flush();
    },
  };
})();
