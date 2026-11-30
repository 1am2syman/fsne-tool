/* Named save boundaries used by Quit and Update. Each editor owns its validation. */
(() => {
  const editors = new Map();
  window.FSNESaves = {
    register(name, flush) { editors.set(name, flush); },
    async flush() {
      document.activeElement?.blur?.();
      for (const flush of editors.values()) await flush();
    },
  };
})();
