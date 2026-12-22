"use strict";

// The same editor runs on the loopback setup page, the PC admin page and the paired phone.
window.PraxisShortcuts = (() => {
  async function request(path, options = {}) {
    const response = await fetch(path, { cache: "no-store", ...options });
    const body = await response.json();
    if (!response.ok) throw new Error(body.detail || "Cannot reach the PC.");
    return body;
  }

  function open(path, { api = request, initial = [], saved = () => {} } = {}) {
    const dialog = document.createElement("dialog");
    dialog.className = "pin-editor";
    dialog.setAttribute("aria-labelledby", "pinsTitle");
    dialog.innerHTML = `
      <div class="pins-bar">
        <button type="button" data-cancel>Cancel</button>
        <h2 id="pinsTitle">Shortcuts</h2>
        <button type="button" data-save disabled>Save</button>
      </div>
      <div class="pins-info" role="status">Finding apps on this PC…</div>
      <button type="button" data-reload hidden>Reload</button>
      <div class="pins-body" hidden>
        <p class="pins-hint">Select a button, then choose an app or control.</p>
        <div class="pins-grid" role="group" aria-label="Shortcuts in order"></div>
        <div class="pins-target"></div>
        <div class="pins-tools">
          <input type="text" aria-label="Button name" placeholder="Button name" maxlength="80" autocomplete="off">
          <button type="button" data-prev aria-label="Move earlier" title="Move earlier">←</button>
          <button type="button" data-next aria-label="Move later" title="Move later">→</button>
          <button type="button" data-remove>Remove</button>
        </div>
        <div class="pins-tabs" role="group" aria-label="Shortcut type">
          <button type="button" data-kind="apps">Apps</button>
          <button type="button" data-kind="controls">Controls</button>
        </div>
        <input type="search" aria-label="Search" autocomplete="off" spellcheck="false">
        <div class="pins-list" role="group" aria-label="Choices"></div>
      </div>`;
    const find = (selector) => dialog.querySelector(selector);
    const info = find(".pins-info");
    const body = find(".pins-body");
    const grid = find(".pins-grid");
    const list = find(".pins-list");
    const search = find('[type="search"]');
    const label = find('[type="text"]');
    const prev = find("[data-prev]");
    const next = find("[data-next]");
    const remove = find("[data-remove]");
    const save = find("[data-save]");
    const cancel = find("[data-cancel]");
    const reload = find("[data-reload]");
    const tabs = dialog.querySelectorAll("[data-kind]");
    let data, catalog, draft, slot, saving = false;
    let kind = "apps";

    const button = (text, onClick) => {
      const item = document.createElement("button");
      item.type = "button";
      item.textContent = text;
      item.onclick = onClick;
      return item;
    };
    const name = pin => pin.label || catalog.get(pin.id)?.name || "Unavailable";
    const normalize = text => text.normalize("NFKC").toLocaleLowerCase().trim();

    function renderList() {
      const query = normalize(search.value);
      const matches = data[kind].filter(item => normalize(item.name).includes(query));
      const fragment = document.createDocumentFragment();
      if (!matches.length) {
        const note = document.createElement("p");
        note.textContent = query ? "No matches." : kind === "apps"
          ? "No apps found. Try Controls or reopen after installing an app." : "No controls available.";
        fragment.append(note);
      }
      for (const choice of matches) {
        const index = draft.findIndex(pin => pin.id === choice.id);
        const entry = button(choice.name, () => {
          draft[slot] = { id: choice.id, label: "" };
          search.value = "";
          render(true);
        });
        if (index !== -1) {
          entry.disabled = true;
          const hint = document.createElement("small");
          hint.textContent = index === slot ? "Selected" : "Button " + (index + 1);
          entry.append(hint);
        }
        fragment.append(entry);
      }
      list.replaceChildren(fragment);
      list.scrollTop = 0;
    }

    function render(focusSlot = false) {
      const pin = draft[slot];
      const missing = draft.some(item => !catalog.has(item.id));
      save.disabled = !draft.length || missing;
      info.textContent = missing ? "Replace or remove unavailable shortcuts." : "";
      reload.hidden = true;
      grid.replaceChildren();
      const slots = Math.min(6, draft.length + 1);
      for (let index = 0; index < slots; index++) {
        const item = draft[index];
        const tile = button("", () => { slot = index; render(true); });
        tile.setAttribute("aria-pressed", String(index === slot));
        const text = document.createElement("span");
        text.textContent = item ? name(item) : "+ Add";
        tile.append(text);
        tile.title = item ? catalog.get(item.id)?.name || "Unavailable" : "Add shortcut";
        if (item && !catalog.has(item.id)) tile.classList.add("missing");
        grid.append(tile);
      }
      const target = catalog.get(pin?.id)?.name;
      find(".pins-target").textContent = pin ? "Button name · " + (target || "Unavailable") : "New button";
      label.value = pin ? name(pin) : "";
      label.placeholder = pin ? target || "Unavailable" : "Choose below";
      label.disabled = remove.disabled = !pin;
      prev.disabled = !pin || slot === 0;
      next.disabled = !pin || slot === draft.length - 1;
      for (const tab of tabs) tab.setAttribute("aria-pressed", String(tab.dataset.kind === kind));
      search.placeholder = kind === "apps" ? "Search PC apps" : "Search controls";
      renderList();
      if (focusSlot) grid.children[slot].focus({ preventScroll: true });
    }

    label.onfocus = () => label.select();
    label.oninput = () => {
      const pin = draft[slot];
      pin.label = label.value.trim();
      if (pin.label === catalog.get(pin.id)?.name) pin.label = "";
      grid.children[slot].firstChild.textContent = name(pin);
    };
    search.oninput = renderList;
    for (const tab of tabs) tab.onclick = () => {
      kind = tab.dataset.kind;
      search.value = "";
      render();
    };
    function move(to) {
      [draft[slot], draft[to]] = [draft[to], draft[slot]];
      slot = to;
      render(true);
    }
    prev.onclick = () => move(slot - 1);
    next.onclick = () => move(slot + 1);
    remove.onclick = () => {
      draft.splice(slot, 1);
      render(true);
    };

    async function load() {
      body.hidden = reload.hidden = true;
      save.disabled = true;
      info.textContent = "Finding apps on this PC…";
      try {
        data = await api(path);
        if (!dialog.open) return;
        catalog = new Map([...data.controls, ...data.apps].map(item => [item.id, item]));
        // Keep this phone's previous local pins until the first shared save.
        const legacy = initial.filter(id => catalog.has(id));
        const defaults = legacy.length ? legacy : data.controls.map(item => item.id);
        draft = data.items.length ? data.items : defaults.slice(0, 6).map(id => ({ id, label: "" }));
        slot = 0;
        search.value = "";
        body.hidden = false;
        render();
      } catch (error) {
        info.textContent = error.message;
        reload.hidden = false;
      }
    }

    cancel.onclick = () => dialog.close();
    dialog.oncancel = event => { if (saving) event.preventDefault(); };
    dialog.onclose = () => dialog.remove();
    reload.onclick = load;
    save.onclick = async () => {
      if (saving || save.disabled) return;
      saving = true;
      body.inert = save.disabled = cancel.disabled = reload.hidden = true;
      info.textContent = "Saving…";
      try {
        const result = await api(path, {
          method: "PUT", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ revision: data.revision, items: draft }),
        });
        dialog.close();
        saved(result);
      } catch (error) {
        info.textContent = error.message;
        reload.hidden = false;
        save.disabled = false;
      } finally {
        saving = body.inert = cancel.disabled = false;
      }
    };
    document.body.append(dialog);
    dialog.showModal();
    load();
  }

  return { open };
})();
