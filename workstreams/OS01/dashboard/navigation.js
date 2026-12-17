"use strict";

function navigationRoute(page, taskView) {
  if (page === "tasks" && taskView === "board") return "tasks/board";
  return page === "onboarding" ? "settings" : page;
}

function createOrbitNavigation() {
  const get = (id) => document.getElementById(id);
  const sidebar = get("sidebar");
  const nav = get("primary-nav");
  const drawer = get("mobile-nav-drawer");
  const menu = get("mobile-nav-toggle");
  const close = get("close-nav-drawer");
  const drawerNav = get("drawer-navigation");
  const narrow = window.matchMedia("(max-width: 1024px)");
  let routePage = null;

  const groups = [...nav.querySelectorAll(".nav-disclosure")].map((container) => {
    const toggle = container.querySelector(".nav-toggle");
    return {
      container, toggle, panel: get(toggle.getAttribute("aria-controls")),
      preview: container.querySelector(".nav-current-child"), spot: null
    };
  });

  function restoreCurrentChild(group) {
    if (group.spot) {
      group.spot.replaceWith(group.preview.firstElementChild);
      group.spot = null;
    }
    group.preview.hidden = true;
  }

  function setExpanded(group, expanded) {
    restoreCurrentChild(group);
    group.toggle.setAttribute("aria-expanded", String(expanded));
    if (!expanded) {
      if (group.panel.contains(document.activeElement)) group.toggle.focus();
      const current = group.panel.querySelector('[aria-current="page"]');
      if (current) {
        group.spot = document.createComment("Active child position");
        current.replaceWith(group.spot);
        group.preview.append(current);
        group.preview.hidden = false;
      }
    }
    group.panel.inert = !expanded;
    group.panel.setAttribute("aria-hidden", String(!expanded));
  }

  function updateCurrent(route, taskView) {
    const page = navigationRoute(route, taskView);
    if (routePage === page) return;
    routePage = page;
    for (const group of groups) restoreCurrentChild(group);
    for (const link of nav.querySelectorAll("a[href]")) {
      if (link.hash === `#${page}`) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
    for (const group of groups) {
      const current = Boolean(group.panel.querySelector('[aria-current="page"]'));
      group.container.toggleAttribute("data-current", current);
      setExpanded(group, current);
    }
  }

  function closeDrawer(reason) {
    if (!drawer.open) return;
    menu.setAttribute("aria-expanded", "false");
    drawer.close(reason);
  }

  function placeNavigation() {
    if (narrow.matches) {
      const focusedInNav = nav.contains(document.activeElement);
      drawerNav.append(nav);
      if (focusedInNav && !drawer.open) menu.focus();
    } else {
      const focusedInDrawer = drawer.contains(document.activeElement);
      closeDrawer("resize");
      sidebar.append(nav);
      if (focusedInDrawer) (nav.querySelector('[aria-current="page"]') || nav.querySelector("a")).focus();
    }
  }

  for (const group of groups) {
    group.toggle.addEventListener("click", () => {
      const opening = group.toggle.getAttribute("aria-expanded") !== "true";
      // Keep the active destination visible even when another section takes its place.
      for (const other of groups) {
        if (other !== group && other.toggle.getAttribute("aria-expanded") === "true") setExpanded(other, false);
      }
      setExpanded(group, opening);
    });
    group.container.addEventListener("keydown", (event) => {
      if (drawer.open || event.key !== "Escape" || group.toggle.getAttribute("aria-expanded") !== "true") return;
      event.preventDefault();
      setExpanded(group, false);
      group.toggle.focus();
    });
  }

  menu.addEventListener("click", () => {
    if (!narrow.matches || drawer.open) return;
    drawer.returnValue = "";
    drawer.showModal();
    menu.setAttribute("aria-expanded", "true");
    (nav.querySelector('[aria-current="page"]') || close).focus();
  });
  close.addEventListener("click", () => closeDrawer("dismiss"));
  drawer.addEventListener("cancel", (event) => {
    event.preventDefault();
    closeDrawer("dismiss");
  });
  drawer.addEventListener("close", () => {
    if (drawer.open) return;
    menu.setAttribute("aria-expanded", "false");
    if (narrow.matches && drawer.returnValue === "dismiss") menu.focus();
  });
  drawer.addEventListener("click", (event) => {
    if (event.target !== drawer) return;
    const rect = drawer.getBoundingClientRect();
    if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) {
      closeDrawer("dismiss");
    }
  });
  nav.addEventListener("click", (event) => {
    const link = event.target.closest("a[href]");
    if (!drawer.open || !link || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    closeDrawer("route");
    if (link.hash === location.hash) get("page-title").focus();
  });
  document.querySelector(".skip").addEventListener("click", (event) => {
    event.preventDefault();
    closeDrawer("route");
    get("main").focus();
  });
  narrow.addEventListener("change", placeNavigation);
  placeNavigation();
  return {updateCurrent, closeForNavigation: () => closeDrawer("route")};
}
