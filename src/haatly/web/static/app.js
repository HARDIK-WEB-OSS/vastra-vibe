(function () {
  "use strict";
  var RECENT_KEY = "haatly.recent";
  var RECENT_MAX = 8;
  var MAAL_KEY = "haatly.maal.";
  var calm = window.matchMedia("(prefers-reduced-motion: reduce)");
  var M = window.Motion || null;
  var rupeeFormat = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2, minimumFractionDigits: 0 });

  function still() {
    return calm.matches || !M;
  }

  function move(element, keyframes, options) {
    if (!element) {
      return Promise.resolve();
    }
    if (still()) {
      return Promise.resolve();
    }
    return Promise.resolve(M.animate(element, keyframes, options || { duration: 0.25, ease: [0.2, 0.8, 0.2, 1] }));
  }

  function spring(bounce, duration) {
    return { type: "spring", bounce: bounce, duration: duration };
  }

  function rupees(paise) {
    return rupeeFormat.format(paise / 100);
  }

  function plainClick(event) {
    return event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey;
  }

  function announce(text) {
    var live = document.getElementById("live");
    if (live) {
      live.textContent = "";
      window.setTimeout(function () { live.textContent = text; }, 30);
    }
  }

  function send(url, options) {
    var settings = options || {};
    var headers = Object.assign({ "HX-Request": "true" }, settings.headers || {});
    return fetch(url, {
      method: settings.method || "GET",
      credentials: "same-origin",
      headers: headers,
      body: settings.body
    });
  }

  function formBody(form, submitter) {
    var data = new FormData(form);
    if (submitter && submitter.name) {
      data.set(submitter.name, submitter.value);
    }
    return new URLSearchParams(data);
  }

  function postForm(form, submitter) {
    return send(form.getAttribute("action"), {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: formBody(form, submitter)
    });
  }

  function shake(element) {
    if (!element) {
      return;
    }
    element.classList.remove("shake");
    void element.offsetWidth;
    element.classList.add("shake");
  }

  function stamp(text, tone) {
    var toast = document.getElementById("stamp-toast");
    if (!toast || still()) {
      return;
    }
    var mark = toast.querySelector(".stamp");
    mark.className = "stamp stamp-lg " + (tone || "");
    mark.textContent = text;
    toast.hidden = false;
    move(mark, { opacity: [0, 0.95], scale: [1.9, 1], rotate: [-14, -6] }, spring(0.45, 0.42))
      .then(function () { return new Promise(function (done) { window.setTimeout(done, 650); }); })
      .then(function () { return move(mark, { opacity: [0.95, 0], scale: [1, 0.96] }, { duration: 0.22 }); })
      .then(function () { toast.hidden = true; });
  }

  function pageStamp() {
    var body = document.body;
    var text = body.getAttribute("data-stamp");
    if (text) {
      stamp(text, body.getAttribute("data-stamp-tone"));
    }
    var flash = document.querySelector("[data-flash]");
    move(flash, { opacity: [0, 1], y: [-8, 0] }, { duration: 0.3 });
  }

  function readRecent() {
    try {
      var stored = JSON.parse(window.localStorage.getItem(RECENT_KEY) || "[]");
      return Array.isArray(stored) ? stored.filter(function (id) { return /^[0-9a-f-]{36}$/.test(id); }) : [];
    } catch (error) {
      return [];
    }
  }

  function writeRecent(ids) {
    try {
      window.localStorage.setItem(RECENT_KEY, JSON.stringify(ids.slice(0, RECENT_MAX)));
    } catch (error) {
      return;
    }
  }

  function rememberProduct() {
    var page = document.querySelector("[data-product-id]");
    if (!page) {
      return;
    }
    var id = page.getAttribute("data-product-id");
    writeRecent([id].concat(readRecent().filter(function (other) { return other !== id; })));
  }

  function showRecent() {
    var section = document.getElementById("recently-viewed");
    var target = document.getElementById("recent-items");
    var ids = readRecent();
    if (!section || !target || ids.length === 0) {
      return;
    }
    var query = ids.map(function (id) { return "id=" + encodeURIComponent(id); }).join("&");
    fetch("/fragments/recent?" + query, { credentials: "same-origin" })
      .then(function (response) { return response.ok ? response.text() : ""; })
      .then(function (html) {
        if (html.trim()) {
          target.innerHTML = html;
          section.hidden = false;
        }
      });
  }

  function confirmations() {
    document.addEventListener("click", function (event) {
      var button = event.target.closest("[data-confirm]");
      if (button && !window.confirm(button.getAttribute("data-confirm"))) {
        event.preventDefault();
        event.stopImmediatePropagation();
      }
    }, true);
  }

  function autosubmit() {
    document.addEventListener("change", function (event) {
      if (event.target.matches("[data-autosubmit]")) {
        event.target.form.submit();
      }
    });
  }

  function busyForms() {
    document.addEventListener("submit", function (event) {
      var button = event.submitter;
      window.setTimeout(function () {
        if (event.defaultPrevented || !button || !button.matches(".btn, [class*='btn-']")) {
          return;
        }
        button.setAttribute("aria-busy", "true");
        button.classList.add("pointer-events-none", "opacity-70");
      }, 0);
    });
    window.addEventListener("pageshow", function () {
      document.querySelectorAll("button[aria-busy=true]").forEach(function (button) {
        button.removeAttribute("aria-busy");
        button.classList.remove("pointer-events-none", "opacity-70");
      });
    });
  }

  function zoom() {
    var dialog = document.getElementById("zoom");
    var image = document.getElementById("zoom-img");
    if (!dialog || !image || typeof dialog.showModal !== "function") {
      return;
    }
    document.addEventListener("click", function (event) {
      var link = event.target.closest("[data-zoom]");
      if (!link) {
        return;
      }
      event.preventDefault();
      image.src = link.getAttribute("href");
      dialog.showModal();
      move(image, { opacity: [0, 1], scale: [0.96, 1] }, { duration: 0.25 });
    });
  }

  function say(box, text) {
    var line = box.querySelector("[data-upload-status]");
    if (line) {
      line.textContent = text;
    }
  }

  function uploadOne(url, file) {
    return fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": file.type || "application/octet-stream" },
      body: file
    });
  }

  function uploader() {
    var box = document.querySelector("[data-uploader]");
    if (!box) {
      return;
    }
    var input = box.querySelector("input[type=file]");
    var url = box.getAttribute("data-upload-url") ||
      "/v1/seller/products/" + box.getAttribute("data-product-id") + "/images";
    input.addEventListener("change", function () {
      var files = Array.prototype.slice.call(input.files);
      var done = 0;
      var failed = 0;
      say(box, "Uploading " + files.length + " photo(s)…");
      files.reduce(function (chain, file) {
        return chain.then(function () {
          return uploadOne(url, file).then(function (response) {
            if (response.ok) {
              done += 1;
            } else {
              failed += 1;
            }
          });
        });
      }, Promise.resolve()).then(function () {
        say(box, done + " uploaded" + (failed ? ", " + failed + " not accepted" : "") + ".");
        if (done) {
          window.location.reload();
        }
      });
    });
  }

  function selectOnFocus() {
    document.querySelectorAll("[data-select-on-focus]").forEach(function (field) {
      field.addEventListener("focus", function () { field.select(); });
    });
  }

  function filtersOpenOnWideScreens() {
    var panel = document.querySelector("[data-filters]");
    if (panel && window.matchMedia("(min-width: 1024px)").matches) {
      panel.open = true;
    }
  }

  function registerWorker() {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/sw.js").catch(function () { return null; });
    }
  }

  function openSheet(dialog, from) {
    if (!dialog || dialog.open) {
      return;
    }
    dialog.showModal();
    var panel = dialog;
    if (from === "right") {
      move(panel, { x: ["100%", "0%"] }, spring(0.12, 0.42));
    } else {
      move(panel, { opacity: [0, 1], y: [28, 0], scale: [0.985, 1] }, spring(0.15, 0.36));
    }
  }

  function closeSheet(dialog, from) {
    if (!dialog || !dialog.open) {
      return Promise.resolve();
    }
    var leave = from === "right" ? { x: ["0%", "100%"] } : { opacity: [1, 0], y: [0, 20] };
    return move(dialog, leave, { duration: 0.2, ease: [0.4, 0, 1, 1] }).then(function () {
      dialog.close();
      dialog.style.transform = "";
      dialog.style.opacity = "";
    });
  }

  function sheetBehaviour(dialog, from, onClose) {
    if (!dialog) {
      return;
    }
    dialog.addEventListener("cancel", function (event) {
      event.preventDefault();
      (onClose || function () { return closeSheet(dialog, from); })();
    });
    dialog.addEventListener("click", function (event) {
      if (event.target === dialog || event.target.closest("[data-close]")) {
        (onClose || function () { return closeSheet(dialog, from); })();
      }
    });
  }

  function bagTargets() {
    return Array.prototype.slice.call(document.querySelectorAll("[data-bag-target]"));
  }

  function visibleBag() {
    return bagTargets().filter(function (element) { return element.offsetParent !== null; })[0] || null;
  }

  function setCount(count) {
    document.querySelectorAll("[data-bag-count]").forEach(function (badge) {
      badge.textContent = String(count);
      badge.classList.toggle("hidden", count <= 0);
    });
    bagTargets().forEach(function (link) {
      link.setAttribute("aria-label", "Bag, " + count + " items");
    });
  }

  function currentCount() {
    var badge = document.querySelector("[data-bag-count]");
    return badge ? parseInt(badge.textContent, 10) || 0 : 0;
  }

  function bounceBag() {
    var target = visibleBag();
    var icon = target ? target.querySelector("[data-bag-icon]") : null;
    move(icon, { scale: [1, 1.28, 0.94, 1], rotate: [0, -8, 6, 0] }, { duration: 0.55, ease: "easeOut" });
    var badge = target ? target.querySelector("[data-bag-count]") : null;
    move(badge, { scale: [0.4, 1.25, 1] }, spring(0.5, 0.45));
  }

  function dropIntoBag(source) {
    var target = visibleBag();
    if (!source || !target || still()) {
      return Promise.resolve();
    }
    var from = source.getBoundingClientRect();
    var icon = (target.querySelector("[data-bag-icon]") || target).getBoundingClientRect();
    var ghost = source.tagName === "IMG" ? source.cloneNode(false) : document.createElement("div");
    ghost.removeAttribute("srcset");
    ghost.removeAttribute("data-quick-target");
    ghost.setAttribute("aria-hidden", "true");
    ghost.className = "pointer-events-none fixed z-[90] rounded-md object-cover shadow-lift" + (source.tagName === "IMG" ? "" : " bg-brand-700");
    var size = Math.min(from.width, 120);
    ghost.style.left = from.left + from.width / 2 - size / 2 + "px";
    ghost.style.top = from.top + from.height / 2 - size * 0.65 + "px";
    ghost.style.width = size + "px";
    ghost.style.height = size * 1.3 + "px";
    document.body.appendChild(ghost);
    var dx = icon.left + icon.width / 2 - (from.left + from.width / 2);
    var dy = icon.top + icon.height / 2 - (from.top + from.height / 2);
    return move(ghost, {
      x: [0, dx * 0.35, dx],
      y: [0, Math.min(dy, 0) - 80, dy],
      scale: [1, 0.7, 0.12],
      opacity: [1, 1, 0.2],
      rotate: [0, -6, 4]
    }, { duration: 0.7, ease: [0.4, 0, 0.2, 1] }).then(function () {
      ghost.remove();
    });
  }

  function loadBag() {
    var body = document.getElementById("bag-body");
    if (!body) {
      return Promise.resolve();
    }
    return send("/fragments/bag").then(function (response) {
      return response.text().then(function (html) {
        if (response.ok) {
          fillBag(html);
        }
      });
    }).catch(function () {
      body.innerHTML = '<p class="p-6 text-sm text-brand-700" role="alert">Your bag could not load. Check your connection and try again.</p>';
    });
  }

  function fillBag(html) {
    var body = document.getElementById("bag-body");
    if (!body) {
      return;
    }
    body.innerHTML = html;
    var drawer = body.querySelector("[data-bag-drawer]");
    if (drawer) {
      setCount(parseInt(drawer.getAttribute("data-count"), 10) || 0);
    }
    if (!still()) {
      M.animate(body.querySelectorAll(".parchi-wrap"), { opacity: [0, 1], y: [12, 0] }, { delay: M.stagger(0.05), duration: 0.3 });
    }
  }

  function bag() {
    var dialog = document.getElementById("bag-drawer");
    if (!dialog || typeof dialog.showModal !== "function") {
      return;
    }
    sheetBehaviour(dialog, "right");
    document.addEventListener("click", function (event) {
      var opener = event.target.closest("[data-bag-open]");
      if (!opener || !plainClick(event)) {
        return;
      }
      event.preventDefault();
      openSheet(dialog, "right");
      loadBag();
    });
    dialog.addEventListener("submit", function (event) {
      var form = event.target;
      if (form.matches("[data-bag-form]")) {
        event.preventDefault();
        var row = form.closest("[data-line]");
        if (row && event.submitter && event.submitter.value === "0") {
          move(row, { opacity: [1, 0], x: [0, 40] }, { duration: 0.2 });
        }
        postForm(form, event.submitter).then(function (response) {
          return response.text().then(function (html) {
            fillBag(html);
            if (response.ok) {
              bounceBag();
            }
          });
        }).catch(function () { shake(form); });
      }
      if (form.matches("[data-pickup-form]")) {
        event.preventDefault();
        var button = form.querySelector("button");
        button.setAttribute("aria-busy", "true");
        button.textContent = "Sending parchi…";
        postForm(form).then(function (response) {
          var next = response.headers.get("HX-Redirect");
          window.location.assign(next || "/bag");
        }).catch(function () {
          button.removeAttribute("aria-busy");
          button.textContent = "Order to pick up · pay at the store";
          shake(form);
        });
      }
    });
  }

  function addToBag() {
    document.addEventListener("submit", function (event) {
      var form = event.target;
      if (!form.matches("[data-add-form]") || !document.getElementById("bag-drawer")) {
        return;
      }
      if (event.submitter && event.submitter.hasAttribute("data-plain-submit")) {
        return;
      }
      event.preventDefault();
      var message = form.querySelector("[data-add-error]");
      var radios = form.querySelectorAll("input[name=variant_id]");
      var chosen = form.querySelector("input[name=variant_id]:checked");
      if (radios.length && !chosen) {
        if (message) {
          message.textContent = "Choose a size or colour first.";
          message.classList.remove("hidden");
        }
        shake(form.querySelector("fieldset") || form);
        return;
      }
      if (message) {
        message.classList.add("hidden");
      }
      var button = event.submitter || form.querySelector("button[type=submit]");
      var label = button ? button.textContent : "";
      var quantityField = form.querySelector("input[name=quantity]");
      var quantity = Math.max(1, parseInt(quantityField ? quantityField.value : "1", 10) || 1);
      var before = currentCount();
      var scope = form.closest("#quick-body") || document;
      var picture = scope.querySelector("[data-quick-target]") || scope.querySelector("[data-product-id] img");
      setCount(before + quantity);
      dropIntoBag(picture).then(bounceBag);
      if (button) {
        button.textContent = "Added to bag";
      }
      announce("Added to your bag");
      postForm(form, event.submitter).then(function (response) {
        return response.text().then(function (html) {
          fillBag(html);
          if (!response.ok) {
            throw new Error("refused");
          }
          stamp("Added", "stamp-leaf");
        });
      }).catch(function () {
        setCount(before);
        if (message) {
          message.textContent = "That could not be added. Try again.";
          message.classList.remove("hidden");
        }
        shake(form);
        stamp("Not added", "stamp-muted");
      }).finally(function () {
        window.setTimeout(function () {
          if (button) {
            button.textContent = label;
          }
        }, 1400);
      });
    });
  }

  function named(element, name) {
    if (element) {
      element.style.viewTransitionName = name;
    }
  }

  function quickView() {
    var dialog = document.getElementById("quick");
    var body = document.getElementById("quick-body");
    if (!dialog || !body || typeof dialog.showModal !== "function") {
      return;
    }
    var source = null;
    function hero() {
      return body.querySelector("[data-quick-target]");
    }
    function close() {
      var target = hero();
      if (document.startViewTransition && !still() && source && target) {
        named(target, "quick-hero");
        var change = document.startViewTransition(function () {
          named(target, "");
          dialog.close();
          named(source, "quick-hero");
        });
        change.finished.finally(function () {
          named(source, "");
          body.innerHTML = "";
        });
        return Promise.resolve();
      }
      return closeSheet(dialog, "up").then(function () { body.innerHTML = ""; });
    }
    sheetBehaviour(dialog, "up", close);
    document.addEventListener("click", function (event) {
      var swap = event.target.closest("[data-swap]");
      if (swap && body.contains(swap)) {
        var target = hero();
        if (target && target.tagName === "IMG") {
          target.removeAttribute("srcset");
          target.src = swap.getAttribute("data-swap");
          move(target, { opacity: [0.4, 1] }, { duration: 0.2 });
        }
        return;
      }
      var link = event.target.closest("a[data-quick]");
      if (!link || !plainClick(event)) {
        return;
      }
      event.preventDefault();
      var card = link.closest("[data-card]") || link;
      source = link.querySelector("[data-quick-img]");
      card.setAttribute("aria-busy", "true");
      move(card, { opacity: [1, 0.75] }, { duration: 0.15 });
      send("/fragments/quick/" + link.getAttribute("data-quick")).then(function (response) {
        return response.text();
      }).then(function (html) {
        card.removeAttribute("aria-busy");
        card.style.opacity = "";
        if (document.startViewTransition && !still() && source) {
          named(source, "quick-hero");
          var change = document.startViewTransition(function () {
            named(source, "");
            body.innerHTML = html;
            named(hero(), "quick-hero");
            dialog.showModal();
          });
          change.finished.finally(function () { named(hero(), ""); });
        } else {
          body.innerHTML = html;
          openSheet(dialog, "up");
        }
      }).catch(function () {
        card.removeAttribute("aria-busy");
        card.style.opacity = "";
        window.location.assign(link.getAttribute("href"));
      });
    });
  }

  function storeShelf() {
    var shelf = document.querySelector("[data-store-shelf]");
    if (!shelf) {
      return;
    }
    var grid = document.getElementById("store-grid");
    var form = shelf.querySelector("[data-shelf-search]");
    var input = form ? form.querySelector("input[name=q]") : null;
    var chips = shelf.querySelector("[data-shelf-chips]");
    var counter = shelf.querySelector("[data-shelf-count]");
    var skeleton = document.getElementById("grid-skeleton");
    var category = "";
    var timer = 0;
    var asked = 0;

    function cards() {
      return Array.prototype.slice.call(grid.querySelectorAll("[data-card]"));
    }

    function nameCards() {
      cards().forEach(function (card) {
        var link = card.querySelector("[data-quick]");
        named(card, link ? "p-" + link.getAttribute("data-quick") : "");
      });
    }

    function transition(change) {
      if (document.startViewTransition && !still()) {
        nameCards();
        var run = document.startViewTransition(function () {
          change();
          nameCards();
        });
        run.finished.finally(function () {
          cards().forEach(function (card) { named(card, ""); });
        });
        return;
      }
      change();
      if (!still()) {
        M.animate(grid.querySelectorAll("[data-card]:not([hidden])"), { opacity: [0, 1], y: [10, 0] }, { delay: M.stagger(0.025), duration: 0.25 });
      }
    }

    function applyChip() {
      var shown = 0;
      cards().forEach(function (card) {
        var hide = category !== "" && card.getAttribute("data-category") !== category;
        card.hidden = hide;
        if (!hide) {
          shown += 1;
        }
      });
      if (counter) {
        counter.textContent = String(shown);
      }
    }

    function search() {
      var q = input.value.trim();
      var ticket = ++asked;
      var slow = window.setTimeout(function () {
        if (ticket === asked && skeleton) {
          grid.setAttribute("aria-busy", "true");
          grid.innerHTML = skeleton.innerHTML;
        }
      }, 260);
      send("/s/" + shelf.getAttribute("data-slug") + "/products?q=" + encodeURIComponent(q)).then(function (response) {
        if (!response.ok) {
          throw new Error("failed");
        }
        return response.text();
      }).then(function (html) {
        window.clearTimeout(slow);
        if (ticket !== asked) {
          return;
        }
        grid.setAttribute("aria-busy", "false");
        transition(function () {
          grid.innerHTML = html;
          applyChip();
        });
        announce(cards().filter(function (card) { return !card.hidden; }).length + " products");
      }).catch(function () {
        window.clearTimeout(slow);
        grid.setAttribute("aria-busy", "false");
        grid.innerHTML = '<p class="col-span-full text-sm text-brand-700" role="alert">Search did not work. Check your connection and try again.</p>';
      });
    }

    if (form && input) {
      form.addEventListener("submit", function (event) {
        event.preventDefault();
        window.clearTimeout(timer);
        search();
      });
      input.addEventListener("input", function () {
        window.clearTimeout(timer);
        timer = window.setTimeout(search, 220);
      });
    }
    if (chips) {
      chips.addEventListener("click", function (event) {
        var chip = event.target.closest("[data-chip]");
        if (!chip) {
          return;
        }
        category = chip.getAttribute("data-chip");
        chips.querySelectorAll("[data-chip]").forEach(function (other) {
          var on = other === chip;
          other.setAttribute("aria-pressed", on ? "true" : "false");
          other.className = (on ? "chip-on" : "chip") + " shrink-0";
        });
        transition(applyChip);
      });
    }
  }

  function v1(method, path, body) {
    return fetch("/v1" + path, {
      method: method,
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Idempotency-Key": window.crypto && window.crypto.randomUUID ? window.crypto.randomUUID() : String(Date.now()) + Math.random()
      },
      body: body === undefined ? undefined : JSON.stringify(body)
    }).then(function (response) {
      if (!response.ok) {
        return response.json().catch(function () { return {}; }).then(function (data) {
          var problem = new Error((data.error && data.error.message) || "not saved");
          throw problem;
        });
      }
      return response.status === 204 ? null : response.json();
    });
  }

  function reorder() {
    var list = document.querySelector("[data-reorder]");
    if (!list) {
      return;
    }
    var status = document.querySelector("[data-order-status]");
    var saving = 0;

    function rows() {
      return Array.prototype.slice.call(list.querySelectorAll(":scope > [data-id]"));
    }

    function number() {
      rows().forEach(function (row, index) {
        var place = row.querySelector("[data-position]");
        if (place) {
          place.textContent = String(index + 1);
        }
      });
    }

    function tell(text, tone) {
      if (!status) {
        return;
      }
      status.innerHTML = "";
      if (tone) {
        var mark = document.createElement("span");
        mark.className = "stamp " + tone;
        mark.textContent = tone === "stamp-leaf" ? "Saved" : "Not saved";
        status.appendChild(mark);
        move(mark, { opacity: [0, 0.9], scale: [1.6, 1] }, spring(0.45, 0.35));
      }
      status.appendChild(document.createTextNode(" " + text));
    }

    function save() {
      window.clearTimeout(saving);
      saving = window.setTimeout(function () {
        tell("Saving the order…");
        var ids = rows().map(function (row) { return row.getAttribute("data-id"); });
        v1("PUT", "/seller/products/order", { product_ids: ids }).then(function () {
          tell("Buyers now see this order on your store.", "stamp-leaf");
        }).catch(function () {
          tell("The order was not saved. Try again.", "stamp");
          shake(list);
        });
      }, 350);
    }

    function flip(changed, work) {
      var before = new Map();
      changed.forEach(function (row) { before.set(row, row.getBoundingClientRect().top); });
      work();
      changed.forEach(function (row) {
        var shift = before.get(row) - row.getBoundingClientRect().top;
        if (shift) {
          move(row, { y: [shift, 0] }, spring(0.2, 0.32));
        }
      });
    }

    list.addEventListener("keydown", function (event) {
      var handle = event.target.closest("[data-handle]");
      if (!handle || (event.key !== "ArrowUp" && event.key !== "ArrowDown")) {
        return;
      }
      event.preventDefault();
      var row = handle.closest("[data-id]");
      var other = event.key === "ArrowUp" ? row.previousElementSibling : row.nextElementSibling;
      if (!other) {
        return;
      }
      flip([row, other], function () {
        if (event.key === "ArrowUp") {
          list.insertBefore(row, other);
        } else {
          list.insertBefore(other, row);
        }
      });
      handle.focus();
      number();
      announce("Moved to position " + (rows().indexOf(row) + 1));
      save();
    });

    list.addEventListener("pointerdown", function (event) {
      var handle = event.target.closest("[data-handle]");
      if (!handle || event.button !== 0) {
        return;
      }
      event.preventDefault();
      var row = handle.closest("[data-id]");
      var startY = event.clientY;
      var offset = 0;
      var moved = false;
      handle.setPointerCapture(event.pointerId);
      row.setAttribute("aria-grabbed", "true");

      function onMove(moveEvent) {
        var dy = moveEvent.clientY - startY - offset;
        row.style.transform = "translateY(" + dy + "px) scale(1.015)";
        var previous = row.previousElementSibling;
        var next = row.nextElementSibling;
        if (next && dy > next.offsetHeight / 2) {
          flip([next], function () { list.insertBefore(next, row); });
          offset += next.offsetHeight;
          moved = true;
        } else if (previous && dy < -previous.offsetHeight / 2) {
          flip([previous], function () { list.insertBefore(previous, row.nextElementSibling); });
          offset -= previous.offsetHeight;
          moved = true;
        }
      }

      function onUp() {
        handle.removeEventListener("pointermove", onMove);
        handle.removeEventListener("pointerup", onUp);
        handle.removeEventListener("pointercancel", onUp);
        row.removeAttribute("aria-grabbed");
        var current = row.style.transform;
        row.style.transform = "";
        if (current && !still()) {
          var match = /translateY\((-?[\d.]+)px\)/.exec(current);
          move(row, { y: [match ? parseFloat(match[1]) : 0, 0], scale: [1.015, 1] }, spring(0.25, 0.35));
        }
        number();
        if (moved) {
          save();
        }
      }

      handle.addEventListener("pointermove", onMove);
      handle.addEventListener("pointerup", onUp);
      handle.addEventListener("pointercancel", onUp);
    });
  }

  function paiseOf(raw) {
    var cleaned = String(raw).replace(/[,₹\s]/g, "");
    if (!/^\d+(\.\d{1,2})?$/.test(cleaned)) {
      return null;
    }
    var parts = cleaned.split(".");
    return parseInt(parts[0], 10) * 100 + (parts[1] ? parseInt((parts[1] + "0").slice(0, 2), 10) : 0);
  }

  function markField(field, ok, text) {
    field.classList.remove("saved-ring", "border-brand-500");
    void field.offsetWidth;
    if (ok) {
      field.classList.add("saved-ring");
      window.setTimeout(function () { field.classList.remove("saved-ring"); }, 1300);
    } else {
      field.classList.add("border-brand-500");
      shake(field);
    }
    field.setAttribute("title", text);
    announce(text);
  }

  function inlineEdits() {
    document.addEventListener("submit", function (event) {
      var form = event.target;
      if (form.matches("[data-inline-price]")) {
        event.preventDefault();
        savePrice(form);
      }
      if (form.matches("[data-inline-stock]")) {
        event.preventDefault();
        saveStock(form);
      }
    });
    document.addEventListener("change", function (event) {
      var form = event.target.form;
      if (!form) {
        return;
      }
      if (form.matches("[data-inline-price]")) {
        savePrice(form);
      }
      if (form.matches("[data-inline-stock]")) {
        saveStock(form);
      }
    });
  }

  function savePrice(form) {
    var field = form.querySelector("input[name=price]");
    if (field.value === field.getAttribute("data-original") || form.hasAttribute("data-pending")) {
      return;
    }
    var paise = paiseOf(field.value);
    if (!paise) {
      markField(field, false, "Enter a price like 1499 or 1499.50");
      return;
    }
    form.setAttribute("data-pending", "");
    v1("PATCH", "/seller/variants/" + form.getAttribute("data-inline-price"), { price_paise: paise }).finally(function () {
      form.removeAttribute("data-pending");
    }).then(function () {
      var shown = paise % 100 === 0 ? String(paise / 100) : (paise / 100).toFixed(2);
      field.value = shown;
      field.setAttribute("data-original", shown);
      markField(field, true, "Price saved: " + rupees(paise));
    }).catch(function (problem) {
      markField(field, false, "Price not saved: " + problem.message);
    });
  }

  function saveStock(form) {
    var field = form.querySelector("input[name=set_to]");
    var wanted = parseInt(field.value, 10);
    var have = parseInt(form.getAttribute("data-on-hand"), 10) || 0;
    if (isNaN(wanted) || wanted < 0) {
      markField(field, false, "Enter how many you have, 0 or more");
      return;
    }
    if (wanted === have || form.hasAttribute("data-pending")) {
      return;
    }
    form.setAttribute("data-pending", "");
    var kind = wanted > have ? "receipts" : "write-downs";
    v1("POST", "/seller/variants/" + form.getAttribute("data-inline-stock") + "/stock/" + kind, { quantity: Math.abs(wanted - have) }).finally(function () {
      form.removeAttribute("data-pending");
    }).then(function () {
      form.setAttribute("data-on-hand", String(wanted));
      markField(field, true, "Stock saved: " + wanted);
    }).catch(function (problem) {
      field.value = String(have);
      markField(field, false, "Stock not saved: " + problem.message);
    });
  }

  function photoOrder() {
    var grid = document.querySelector("[data-photo-order]");
    if (!grid) {
      return;
    }
    var status = document.querySelector("[data-photo-status]");
    var dragged = null;

    function tiles() {
      return Array.prototype.slice.call(grid.querySelectorAll(":scope > [data-id]"));
    }

    function number() {
      tiles().forEach(function (tile, index) {
        var place = tile.querySelector("[data-position]");
        if (place) {
          place.textContent = index === 0 ? "Cover" : String(index + 1);
        }
      });
    }

    grid.addEventListener("dragstart", function (event) {
      dragged = event.target.closest("[data-id]");
      if (!dragged) {
        return;
      }
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", dragged.getAttribute("data-id"));
      dragged.classList.add("opacity-40");
    });

    grid.addEventListener("dragover", function (event) {
      var over = event.target.closest("[data-id]");
      if (!dragged || !over || over === dragged) {
        event.preventDefault();
        return;
      }
      event.preventDefault();
      var list = tiles();
      var before = new Map();
      list.forEach(function (tile) { before.set(tile, tile.getBoundingClientRect()); });
      if (list.indexOf(over) < list.indexOf(dragged)) {
        grid.insertBefore(dragged, over);
      } else {
        grid.insertBefore(dragged, over.nextElementSibling);
      }
      list.forEach(function (tile) {
        var was = before.get(tile);
        var now = tile.getBoundingClientRect();
        if (tile !== dragged && (was.left !== now.left || was.top !== now.top)) {
          move(tile, { x: [was.left - now.left, 0], y: [was.top - now.top, 0] }, spring(0.2, 0.3));
        }
      });
    });

    grid.addEventListener("dragend", function () {
      if (!dragged) {
        return;
      }
      dragged.classList.remove("opacity-40");
      dragged = null;
      number();
      var ids = tiles().map(function (tile) { return tile.getAttribute("data-id"); });
      if (status) {
        status.textContent = "Saving photo order…";
      }
      v1("PUT", "/seller/products/" + grid.getAttribute("data-photo-order") + "/images/order", { image_ids: ids }).then(function () {
        if (status) {
          status.innerHTML = '<span class="stamp stamp-leaf">Saved</span> The first photo is your cover.';
        }
      }).catch(function () {
        if (status) {
          status.textContent = "The photo order was not saved. Try again.";
        }
        shake(grid);
      });
    });
  }

  function unroll() {
    var panel = document.querySelector("[data-unroll]");
    if (!panel) {
      return;
    }
    var sheet = panel.querySelector(".parchi-wrap");
    var mark = panel.querySelector(".parchi-stamp");
    var done = panel.querySelector("[data-unroll-close]");
    var veil = document.createElement("div");
    veil.className = "fixed inset-0 z-[55] bg-ink/40";
    veil.setAttribute("aria-hidden", "true");
    panel.parentNode.insertBefore(veil, panel);
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-modal", "true");
    if (done) {
      done.focus();
    }
    if (!still()) {
      if (mark) {
        mark.style.opacity = "0";
      }
      move(veil, { opacity: [0, 1] }, { duration: 0.25 });
      move(panel, { x: ["110%", "0%"] }, spring(0.18, 0.5)).then(function () {
        return move(sheet, { clipPath: ["inset(0 0 100% 0)", "inset(0 0 0% 0)"] }, { duration: 0.65, ease: [0.3, 0.7, 0.2, 1] });
      }).then(function () {
        if (mark) {
          mark.style.opacity = "";
          return move(mark, { opacity: [0, 1], scale: [2, 1], rotate: [-16, 0] }, spring(0.5, 0.4));
        }
        return null;
      });
    }
    function close() {
      move(panel, { x: ["0%", "110%"] }, { duration: 0.25, ease: [0.4, 0, 1, 1] }).then(function () {
        panel.remove();
        veil.remove();
        var url = new URL(window.location.href);
        url.searchParams.delete("placed");
        window.history.replaceState(null, "", url.toString());
      });
      move(veil, { opacity: [1, 0] }, { duration: 0.25 });
    }
    veil.addEventListener("click", close);
    if (done) {
      done.addEventListener("click", close);
    }
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && document.body.contains(panel)) {
        close();
      }
    });
  }

  function maal() {
    var section = document.querySelector("[data-maal]");
    var form = document.getElementById("maal-form");
    if (!section || !form) {
      return;
    }
    var key = MAAL_KEY + section.getAttribute("data-store");
    var dialog = document.getElementById("maal-drawer");
    var bar = section.querySelector("[data-maal-bar]");
    var lines = dialog.querySelector("[data-maal-lines]");
    var sendBox = dialog.querySelector("[data-maal-send]");
    var inline = form.querySelector("[data-maal-inline]");
    var problem = dialog.querySelector("[data-maal-error]");
    var rows = Array.prototype.slice.call(section.querySelectorAll("[data-maal-row]"));

    Array.prototype.slice.call(inline.children).forEach(function (child) {
      child.querySelectorAll("input, textarea, button").forEach(function (field) { field.setAttribute("form", "maal-form"); });
      if (child.matches("button")) {
        child.setAttribute("form", "maal-form");
        child.classList.add("w-full");
      }
      sendBox.appendChild(child);
    });
    inline.hidden = true;
    sheetBehaviour(dialog, "right");

    function qty(row) {
      return parseInt(row.querySelector("[data-maal-qty]").value, 10) || 0;
    }

    function store() {
      var saved = {};
      rows.forEach(function (row) {
        if (qty(row) > 0) {
          saved[row.getAttribute("data-maal-row")] = qty(row);
        }
      });
      try {
        window.localStorage.setItem(key, JSON.stringify(saved));
      } catch (error) {
        return;
      }
    }

    function render() {
      var chosen = rows.filter(function (row) { return qty(row) > 0; });
      var total = 0;
      lines.innerHTML = "";
      chosen.forEach(function (row) {
        var count = qty(row);
        var price = parseInt(row.getAttribute("data-price"), 10);
        var minimum = parseInt(row.getAttribute("data-min"), 10);
        total += price * count;
        var item = document.createElement("li");
        item.className = "parchi-line";
        var name = document.createElement("span");
        name.className = "min-w-0 truncate font-sans text-[13px]";
        name.textContent = row.getAttribute("data-title") + " · " + row.getAttribute("data-label");
        var amount = document.createElement("span");
        amount.className = count < minimum ? "text-brand-700" : "text-gray-600";
        amount.textContent = "×" + count + (count < minimum ? " (min " + minimum + ")" : "");
        var leader = document.createElement("span");
        leader.className = "leader";
        var sum = document.createElement("span");
        sum.textContent = rupees(price * count);
        item.append(name, amount, leader, sum);
        lines.appendChild(item);
      });
      if (!chosen.length) {
        lines.innerHTML = '<li class="parchi-line text-gray-600">Nothing yet. Use “Add to maal” on a line.</li>';
      } else {
        var last = document.createElement("li");
        last.className = "parchi-line mt-1 border-t border-ink/70 pt-1 font-semibold";
        last.innerHTML = '<span class="font-sans text-[13px]">Total</span><span class="leader"></span><span></span>';
        last.lastChild.textContent = rupees(total);
        lines.appendChild(last);
      }
      bar.hidden = chosen.length === 0;
      bar.querySelector("[data-maal-count]").textContent = chosen.length + (chosen.length === 1 ? " line" : " lines");
      bar.querySelector("[data-maal-total]").textContent = chosen.length ? rupees(total) : "";
      rows.forEach(function (row) {
        var button = row.querySelector("[data-maal-add]");
        button.textContent = qty(row) > 0 ? "In maal list" : "Add to maal";
      });
    }

    try {
      var saved = JSON.parse(window.localStorage.getItem(key) || "{}");
      rows.forEach(function (row) {
        var found = saved[row.getAttribute("data-maal-row")];
        if (found) {
          row.querySelector("[data-maal-qty]").value = String(found);
        }
      });
    } catch (error) {
      saved = {};
    }

    rows.forEach(function (row) {
      var button = row.querySelector("[data-maal-add]");
      var field = row.querySelector("[data-maal-qty]");
      button.hidden = false;
      button.addEventListener("click", function () {
        var minimum = parseInt(row.getAttribute("data-min"), 10) || 1;
        if (qty(row) < minimum) {
          field.value = String(minimum);
        }
        store();
        render();
        var icon = bar.querySelector("[data-maal-icon]");
        if (!still() && !bar.hidden) {
          var from = button.getBoundingClientRect();
          var to = icon.getBoundingClientRect();
          var chip = document.createElement("span");
          chip.className = "ledger pointer-events-none fixed z-[90] rounded-full bg-gold-400 px-2 py-1 text-xs text-ink shadow-lift";
          chip.textContent = "+" + qty(row);
          chip.style.left = from.left + "px";
          chip.style.top = from.top + "px";
          document.body.appendChild(chip);
          move(chip, { x: [0, to.left - from.left], y: [0, to.top - from.top], scale: [1, 0.5], opacity: [1, 0.3] }, { duration: 0.55, ease: [0.4, 0, 0.2, 1] }).then(function () {
            chip.remove();
            move(icon, { scale: [1, 1.35, 1], rotate: [0, -10, 0] }, { duration: 0.45 });
          });
        }
        announce(row.getAttribute("data-title") + " added to your maal list");
      });
      field.addEventListener("input", function () {
        store();
        render();
      });
    });

    bar.addEventListener("click", function () {
      render();
      openSheet(dialog, "right");
    });

    form.addEventListener("submit", function (event) {
      var short = rows.filter(function (row) {
        return qty(row) > 0 && qty(row) < (parseInt(row.getAttribute("data-min"), 10) || 1);
      });
      var any = rows.some(function (row) { return qty(row) > 0; });
      if (!any || short.length) {
        event.preventDefault();
        problem.textContent = !any ? "Add some maal first." : "Each line must meet the store's minimum quantity.";
        problem.classList.remove("hidden");
        shake(lines.closest(".parchi-wrap"));
        if (!dialog.open) {
          openSheet(dialog, "right");
        }
        return;
      }
      try {
        window.localStorage.removeItem(key);
      } catch (error) {
        return;
      }
    });
    render();
  }

  function cardsEnter() {
    if (still()) {
      return;
    }
    var cards = Array.prototype.filter.call(document.querySelectorAll("main [data-card]"), function (card) {
      return card.getBoundingClientRect().top < window.innerHeight;
    });
    if (cards.length) {
      M.animate(cards, { opacity: [0, 1], y: [14, 0] }, { delay: M.stagger(0.04), duration: 0.4, ease: [0.2, 0.8, 0.2, 1] });
    }
  }

  function newContent() {
    document.body.addEventListener("htmx:afterSwap", function (event) {
      if (!still()) {
        M.animate(event.target.querySelectorAll("[data-card]"), { opacity: [0, 1], y: [10, 0] }, { delay: M.stagger(0.02), duration: 0.25 });
      }
    });
  }

  function missingPhotos() {
    document.addEventListener("error", function (event) {
      var image = event.target;
      if (!(image instanceof HTMLImageElement) || image.dataset.missing) {
        return;
      }
      image.dataset.missing = "1";
      image.removeAttribute("srcset");
      image.src = "data:,";
      image.classList.add("photo-missing");
    }, true);
  }

  missingPhotos();

  document.addEventListener("DOMContentLoaded", function () {
    filtersOpenOnWideScreens();
    rememberProduct();
    showRecent();
    confirmations();
    autosubmit();
    busyForms();
    zoom();
    uploader();
    selectOnFocus();
    bag();
    addToBag();
    quickView();
    storeShelf();
    reorder();
    photoOrder();
    inlineEdits();
    unroll();
    maal();
    cardsEnter();
    newContent();
    pageStamp();
    registerWorker();
  });
}());
