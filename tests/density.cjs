"use strict";
// Run node tests/sidebar.cjs --density to reuse its isolated dashboard, fixture, browser and cleanup.
const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");

function measurements() {
  const visible = selector => [...document.querySelectorAll(selector)].filter(node => node.getClientRects().length && !node.closest(".visually-hidden"));
  const style = (node, key) => parseFloat(getComputedStyle(node)[key]) || 0;
  const sizes = selector => [...new Set(visible(selector).map(node => style(node, "fontSize")))];
  const clipped = visible("main :is(h1,h2,h3,p,button,a,label,dd,summary,.pill,.panel,.console-card,.record,.console-record)").filter(node =>
    node.clientWidth && node.scrollWidth > node.clientWidth + 2 && !["auto","scroll"].includes(getComputedStyle(node).overflowX));
  const cards = visible(".content :is(.panel,.console-card,.metric,.console-record,.record)");
  const gaps = cards.map(node => Math.max(...["marginBottom","paddingTop","paddingBottom","rowGap"].map(k => style(node,k))));
  const heading = document.querySelector(".page-heading");
  const first = [...document.querySelector(".content").children].find(node =>
    node.getClientRects().length && node.offsetHeight && node.getBoundingClientRect().top >= heading.getBoundingClientRect().bottom);
  return {
    base: style(document.querySelector("main"), "fontSize"), title: sizes("#page-title"), headings: sizes("main h2"),
    body: sizes(".content p"), secondary: sizes("main .subtle"),
    headingGap: first ? Math.round(first.getBoundingClientRect().top - heading.getBoundingClientRect().bottom) : null,
    maxCardSpace: Math.max(0,...gaps), height: document.documentElement.scrollHeight,
    overflow: document.documentElement.scrollWidth - innerWidth,
    clipped: clipped.map(n => n.tagName + "." + n.className).slice(0,8),
    active: document.querySelector("#primary-nav [aria-current=page]")?.hash,
    theme: document.documentElement.dataset.theme
  };
}

module.exports = async function density({openPage, origin, screens, groups, failures, marker}) {
  const rows = [];
  assert.equal(new Set(groups.flat()).size, 25);
  await Promise.all([1440,375].flatMap(width => ["light","dark"].map(async theme => {
    const mobile = width < 1025, tag = (mobile ? "mobile" : "desktop") + "-" + theme;
    const issues = [];
    const {context, page} = await openPage(origin, issues, {width, height: mobile ? 812 : 900, theme, mobile});
    try {
      await page.emulateMedia({reducedMotion:"reduce"});
      for (const route of groups.flat()) {
        await page.evaluate(hash => { location.hash = hash; }, route);
        await page.waitForFunction(target => document.querySelector("#primary-nav [aria-current=page]")?.hash === "#" + target &&
          document.querySelector("#dashboard-loading").hidden, route);
        await page.evaluate(async () => {
          await document.fonts.ready;
          await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
          window.scrollTo(0,0);
        });
        const snapshot = await page.evaluate(measurements);
        const key = tag + "-" + route.replace("/", "-");
        rows.push({key,...snapshot});
        await page.screenshot({path:path.join(screens,key+".png"), fullPage:true, animations:"disabled"});
        if (snapshot.theme !== theme || snapshot.active !== "#" + route || snapshot.overflow > 1 ||
            snapshot.clipped.length || snapshot.base !== 13 || Math.max(...snapshot.title) !== 20 ||
            Math.max(...snapshot.headings) > 16 || Math.max(...snapshot.secondary) > 13 || snapshot.maxCardSpace > 18 || Math.max(...snapshot.body) > 14 || snapshot.headingGap > 20 ||
            await page.locator("body").innerText().then(text => text.includes(marker))) {
          failures.push(key);
          console.error(key,JSON.stringify(snapshot));
        }
      }
      console.log(tag, "25 routes measured");
      failures.push(...issues.map(issue => tag + " " + issue));
    } finally {
      await context.close();
    }
  })));
  fs.writeFileSync(path.join(screens, "density.json"), JSON.stringify(rows.sort((a,b) => a.key.localeCompare(b.key)),null,2));
  assert.equal(rows.length,100);
};
