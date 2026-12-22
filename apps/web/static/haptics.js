const VIBRATION_PATTERNS = Object.freeze({
  // Approximate Apple's compact transient impacts within the duration-only Web API.
  selection: 4,
  light: 5,
  success: 6,
  warning: [24, 80, 18],
  error: [26, 65, 26, 65, 26],
  diagnostic: 6,
});

class VibrationApiAdapter {
  static create(environment) {
    return typeof environment.navigator?.vibrate === "function"
      ? new VibrationApiAdapter(environment.navigator)
      : null;
  }

  constructor(navigatorObject) {
    this.navigator = navigatorObject;
    this.mode = "vibration-api";
  }

  trigger(kind) {
    return this.navigator.vibrate(VIBRATION_PATTERNS[kind] || VIBRATION_PATTERNS.selection);
  }

  attach() {}

  attachSurface() {
    return null;
  }

  cancel() {
    this.navigator.vibrate(0);
  }
}

class WebKitSwitchAdapter {
  static create(environment) {
    const navigatorObject = environment.navigator;
    const appleTouchDevice =
      /iPhone|iPad|iPod/i.test(navigatorObject?.userAgent || "") ||
      (navigatorObject?.platform === "MacIntel" && navigatorObject?.maxTouchPoints > 1);
    return appleTouchDevice ? new WebKitSwitchAdapter(environment.document) : null;
  }

  constructor(documentObject) {
    this.document = documentObject;
    this.mode = "webkit-switch";
  }

  trigger() {
    // Safari only produces the switch haptic for a trusted, direct touch.
    // Programmatic click()/checked changes deliberately do not pretend to work.
    return false;
  }

  attach(root = this.document) {
    for (const element of root.querySelectorAll("button:not([data-haptic='off'])")) {
      this.attachSurface(element, { touchAction: "manipulation", borderRadius: "999px" });
    }
  }

  attachSurface(element, { touchAction = "none", borderRadius = "inherit" } = {}) {
    if (!element) return null;
    const existing = [...element.children].find(
      (child) => child.matches?.("input[data-haptic-trigger]"),
    );
    if (existing) return existing;

    const switchElement = this.document.createElement("input");
    switchElement.type = "checkbox";
    switchElement.tabIndex = -1;
    switchElement.setAttribute("switch", "");
    switchElement.setAttribute("data-haptic-trigger", "");
    switchElement.setAttribute("data-haptic-surface", "");
    switchElement.setAttribute("aria-hidden", "true");
    // An interactive child receives its own default activation: toggling this
    // switch does not activate a containing submit button in iOS Safari.
    switchElement.addEventListener("click", () => {
      if (element.matches("button") && element.type === "submit" && !element.disabled) {
        element.form?.requestSubmit(element);
      }
    });
    switchElement.style.cssText =
      "position:absolute;inset:0;z-index:3;width:100%;height:100%;margin:0;opacity:0;" +
      `border-radius:${borderRadius};touch-action:${touchAction};` +
      "-webkit-tap-highlight-color:transparent;";
    const position = getComputedStyle(element).position;
    if (!position || position === "static") element.style.position = "relative";
    element.append(switchElement);
    return switchElement;
  }

  cancel() {}
}

class NoopAdapter {
  constructor() {
    this.mode = "none";
  }

  trigger() {
    return false;
  }

  cancel() {}

  attach() {}

  attachSurface() {
    return null;
  }
}

function createHaptics(
  environment = globalThis,
  adapterFactories = [VibrationApiAdapter, WebKitSwitchAdapter],
) {
  const adapter =
    adapterFactories.map((factory) => factory.create(environment)).find(Boolean) || new NoopAdapter();
  return Object.freeze({
    status() {
      return Object.freeze({
        supported: adapter.mode !== "none",
        mode: adapter.mode || "none",
      });
    },
    trigger(kind = "selection") {
      try {
        return Boolean(adapter.trigger(kind));
      } catch {
        return false;
      }
    },
    attach(root) {
      try {
        adapter.attach(root);
      } catch {}
    },
    attachSurface(element, options) {
      try {
        return adapter.attachSurface(element, options);
      } catch {
        return null;
      }
    },
    cancel() {
      try {
        adapter.cancel();
      } catch {}
    },
  });
}

function createRateLimiter(hapticsApi, frequencyHz = 8) {
  const frequency = Math.max(0, Math.min(20, Number(frequencyHz) || 0));
  const interval = frequency > 0 ? 1000 / frequency : Number.POSITIVE_INFINITY;
  let lastTriggeredAt = Number.NEGATIVE_INFINITY;
  return Object.freeze({
    trigger(kind = "selection", force = false) {
      if (frequency <= 0) return false;
      const now = globalThis.performance?.now?.() ?? Date.now();
      if (!force && now - lastTriggeredAt < interval) return false;
      lastTriggeredAt = now;
      return hapticsApi.trigger(kind);
    },
    reset() {
      lastTriggeredAt = Number.NEGATIVE_INFINITY;
    },
  });
}

const haptics = createHaptics();
globalThis.PraxisHaptics = Object.freeze({
  create: createHaptics,
  createRateLimiter(frequencyHz) {
    return createRateLimiter(haptics, frequencyHz);
  },
  haptics,
});
