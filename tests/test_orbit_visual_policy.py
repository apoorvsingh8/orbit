"""Rendered Orbit checks for navigation, action controls, and edge accents."""

import os


EDGE_AUDIT = r"""
    await send('DOM.enable');
    await send('CSS.enable');
    function collectStyles(root, controls) {
      const auditStyles = {
        visible(node) {
          const {width, height} = node.getBoundingClientRect();
          return width > 0 && height > 0 && getComputedStyle(node).visibility === 'visible';
        },
        painted(color) {
          return Boolean(color && color !== 'transparent' && !/^rgba\(.*[, /]0\s*\)$/.test(color));
        },
        border(style, side) {
          return !['none', 'hidden'].includes(style['border' + side + 'Style'])
            && this.painted(style['border' + side + 'Color']) ? parseFloat(style['border' + side + 'Width']) : 0;
        },
        scope(node) {
          return node.id ? '#' + node.id : `${node.tagName.toLowerCase()}.${Array.from(node.classList).join('.')}`;
        },
        rail(style, height) {
          const left = this.border(style, 'Left'), right = this.border(style, 'Right');
          if (left > right || (left && right && style.borderLeftColor !== style.borderRightColor
            && style.borderLeftColor !== style.borderTopColor && style.borderLeftColor !== style.borderBottomColor)) {
            return 'left-only border';
          }
          const layers = style.boxShadow.match(/(?:[^,()]|\([^)]*\))+/g) || [];
          if (height >= 24 && layers.some(layer => {
            const [x, y = 0] = (layer.match(/-?[\d.]+px/g) || []).map(parseFloat);
            return /\binset\b/.test(layer) && x > 0 && Math.abs(y) <= 1;
          })) return 'offset inset rail';
          return '';
        },
        leftPseudo(style, box) {
          if (['none', 'normal'].includes(style.content) || style.display === 'none') return '';
          const abs = ['absolute', 'fixed'].includes(style.position);
          const width = parseFloat(style.width), height = parseFloat(style.height), left = parseFloat(style.left);
          const edge = abs && Number.isFinite(left) && Math.abs(left) <= 2;
          const narrow = Number.isFinite(width) && width <= 10;
          const heightRatio = height / box.height;
          if (edge && narrow && height >= 22 && heightRatio >= .35
            && (this.painted(style.backgroundColor) || style.backgroundImage !== 'none'
              || this.border(style, 'Left') || this.border(style, 'Right'))) return 'left-pinned pseudo rail';
          return '';
        },
        bound(node) {
          const style = getComputedStyle(node);
          if (['Left', 'Right', 'Top', 'Bottom'].every(side => this.border(style, side) > 0)) return true;
          let parent = node.parentElement;
          let surface;
          while (parent && !surface) {
            const paint = getComputedStyle(parent).backgroundColor;
            if (this.painted(paint)) surface = paint;
            parent = parent.parentElement;
          }
          return this.painted(style.backgroundColor) && style.backgroundColor !== surface && parseFloat(style.paddingInlineStart) >= 4;
        },
        quietNavigation(node) {
          return node.matches('#primary-nav a[href], #primary-nav button.nav-toggle');
        },
        chevron(node) {
          const style = getComputedStyle(node);
          if (style.display === 'list-item' &&
              (style.listStyleType !== 'none' || !['normal', 'none', '""'].includes(getComputedStyle(node, '::marker').content))) {
            return true;
          }
          if (style.backgroundImage !== 'none' && style.backgroundRepeat.split(',').every(value => value.trim() === 'no-repeat')
            && style.backgroundSize !== 'auto') return true;
          return ['::before', '::after'].some(pseudo => {
            const glyph = getComputedStyle(node, pseudo);
            return !['normal', 'none'].includes(glyph.content)
              && (glyph.content !== '""' || glyph.transform !== 'none' || glyph.maskImage !== 'none'
                || glyph.backgroundImage !== 'none' || this.border(glyph, 'Bottom') > 0 || this.border(glyph, 'Right') > 0);
          }) || Boolean(node.querySelector('svg, [class*="chevron"]'));
        },
        gather(root, controls) {
          const problems = [];
          const all = [root, ...root.querySelectorAll('*')].filter(node => this.visible(node));
          for (const node of all) {
            const bounds = node.getBoundingClientRect();
            const pattern = [
              this.rail(getComputedStyle(node), bounds.height),
              this.leftPseudo(getComputedStyle(node, '::before'), bounds),
              this.leftPseudo(getComputedStyle(node, '::after'), bounds)
            ].filter(Boolean);
            if (pattern.length) problems.push([this.scope(node), ...pattern]);
          }
          for (const control of controls ? all.filter(node => node.matches(controls)) : []) {
            if (!this.visible(control) || control.matches(':disabled')) continue;
            const navigation = this.quietNavigation(control);
            const textLink = control.matches('a.secondary-link[href]');
            if (!navigation && !textLink && !this.bound(control)) {
              problems.push([this.scope(control), 'no visible control boundary']);
            }
            if (textLink && !getComputedStyle(control).textDecorationLine.includes('underline')) {
              problems.push([this.scope(control), 'text link has no underline']);
            }
            if (control.matches('summary, .nav-toggle') && !this.chevron(control)) {
              problems.push([this.scope(control), 'disclosure has no state chevron']);
            }
          }
          return {visited: all.length, problems};
        }
      };
      return auditStyles.gather(root, controls);
    }

    const browserAudit = `(${collectStyles.toString()})`;

    async function checkEdges(label, root = 'body',
        controls = 'nav a, summary, select, button, input[type="password"]') {
      const result = await evaluate(`${browserAudit}(document.querySelector(${JSON.stringify(root)}),
        ${JSON.stringify(controls)})`);
      assert(result.visited > 0, `Nothing rendered for ${label}`);
      assert.deepEqual(result.problems, [], `Computed boundaries at ${label}`);
    }

    async function checkControlStates(selector, label, {quietHover = false} = {}) {
      const states = [['hover'], ['focus', 'focus-visible'], ['active']];
      const replaced = error => /Could not find node with given id|No node with given id/i.test(String(error));
      const appearance = `(() => {
        const node = document.querySelector(${JSON.stringify(selector)});
        const style = getComputedStyle(node);
        const label = getComputedStyle(node.querySelector('span') || node);
        return [style.color, style.backgroundColor, label.fontWeight, label.textDecorationLine];
      })()`;
      for (const forcedPseudoClasses of states) {
        for (let attempt = 0; attempt < 3; attempt++) {
          let nodeId;
          try {
            const {root} = await send('DOM.getDocument');
            ({nodeId} = await send('DOM.querySelector', {nodeId: root.nodeId, selector}));
            assert(nodeId, `There's no ${label} control`);
            const checkHover = quietHover && forcedPseudoClasses.includes('hover');
            const resting = checkHover ? await evaluate(appearance) : null;
            await send('CSS.forcePseudoState', {nodeId, forcedPseudoClasses});
            await checkEdges(`${label}: ${forcedPseudoClasses.join('+')}`, selector, 'button, select, summary, nav a, input');
            if (checkHover) {
              await waitFor(`JSON.stringify(${appearance}) !== ${JSON.stringify(JSON.stringify(resting))}`,
                label + ' uses a visible hover cue');
            }
            if (forcedPseudoClasses.includes('focus-visible')) {
              const outline = await evaluate(`(() => {
                const style = getComputedStyle(document.querySelector(${JSON.stringify(selector)}));
                return {width: parseFloat(style.outlineWidth), style: style.outlineStyle, color: style.outlineColor};
              })()`);
              assert(outline.width > 0 && outline.style !== 'none' && outline.color !== 'transparent' && !/^rgba\(.*[, /]0\s*\)$/.test(outline.color),
                `${label} needs a visible keyboard focus outline`);
            }
            break;
          } catch (error) {
            if (!replaced(error) || attempt === 2) throw error;
            await sleep(30);
          } finally {
            if (nodeId) await send('CSS.forcePseudoState', {nodeId, forcedPseudoClasses: []})
              .catch(error => { if (!replaced(error)) throw error; });
          }
        }
      }
    }

    async function checkQuietNavigation(width) {
      const selected = '#primary-nav a[aria-current="page"]';
      const ordinary = '#primary-nav .nav-group:first-child a:not([aria-current])';
      const geometry = await evaluate(`(() => {
        const selected = document.querySelector(${JSON.stringify(selected)});
        const ordinary = document.querySelector(${JSON.stringify(ordinary)});
        const toggle = document.querySelector('#primary-nav #manage-toggle');
        const transparent = color => ['transparent', 'rgba(0, 0, 0, 0)'].includes(color);
        function item(node) {
          const css = getComputedStyle(node);
          let parent = node.parentElement;
          while (parent && transparent(getComputedStyle(parent).backgroundColor)) parent = parent.parentElement;
          const surface = parent && getComputedStyle(parent).backgroundColor;
          return {
            width: node.getBoundingClientRect().width,
            height: node.getBoundingClientRect().height,
            edges: ['Top', 'Right', 'Bottom', 'Left'].map(side =>
              parseFloat(css['border' + side + 'Width']) > 0 &&
              !transparent(css['border' + side + 'Color'])),
            filled: !transparent(css.backgroundColor) && css.backgroundColor !== surface,
            cues: [css.color, css.backgroundColor, css.fontWeight, css.textDecorationLine]
          };
        }
        return {selected: item(selected), ordinary: item(ordinary), toggle: item(toggle), tag: toggle.tagName,
                expanded: toggle.getAttribute('aria-expanded'), controls: Boolean(document.getElementById(toggle.getAttribute('aria-controls')))};
      })()`);
      for (const name of ['ordinary', 'selected', 'toggle']) {
        const target = geometry[name];
        const minimum = width === 360 ? 44 : 24;
        assert(target.width >= minimum && target.height >= minimum, `Usable ${name} navigation target at ${width}px`);
        assert(!target.edges.every(Boolean), `${name} navigation should not have a button frame`);
      }
      assert(!geometry.ordinary.filled && !geometry.toggle.filled, 'Idle navigation has no persistent pill fill');
      assert.notDeepEqual(geometry.selected.cues, geometry.ordinary.cues, 'Selected page has a visible cue');
      assert.equal(geometry.tag, 'BUTTON', 'Navigation group remains a real disclosure button');
      assert(geometry.controls && ['true', 'false'].includes(geometry.expanded), 'Disclosure exposes its controlled group and state');
      await checkControlStates(ordinary, 'quiet navigation link', {quietHover: true});
      await checkControlStates(selected, 'selected navigation');
      await checkControlStates('#primary-nav #manage-toggle', 'quiet navigation disclosure', {quietHover: true});
    }
"""


def with_visual_policy(actions, probes):
    if os.environ.get("PROJECT_OS_ORBIT_BOUNDARIES") != "1":
        return actions
    return EDGE_AUDIT + actions + probes


SURFACE_PROBES = r"""
    const navRoutes = mode === 'orbit' ? await evaluate(`Array.from(document.querySelectorAll('#primary-nav a[href^="#"]'),
      link => link.getAttribute('href').slice(1)).filter((route, index, routes) => routes.indexOf(route) === index)`) : [];
    if (mode === 'orbit') assert(navRoutes.length >= 24, 'Existing Orbit screens must remain reachable');

    async function checkDashboardRoutes(visualMode, width) {
      for (const route of [...navRoutes, 'settings/subscriptions']) {
        await evaluate(`location.hash = ${JSON.stringify(route)}`);
        const active = JSON.stringify('#' + (route === 'tasks/board' ? route : route.split('/')[0]));
        await waitFor(`Array.from(document.querySelectorAll('#primary-nav [aria-current="page"]'))
          .some(node => node.getAttribute('href') === ${active})`, 'active route: ' + route);
        await checkEdges(`dashboard ${route} ${visualMode} ${width}`);
      }
      await evaluate("location.hash = 'workspace'");
      await waitFor("document.querySelector('#workspace-v18')?.getClientRects().length > 0", 'workspace restored');
    }

    for (const visualMode of ['light', 'dark']) {
      if (await evaluate('document.documentElement.dataset.theme') !== visualMode) {
        await evaluate('document.querySelector("#theme-toggle").click()');
      }
      for (const width of [1440, 360]) {
        await send('Emulation.setDeviceMetricsOverride', {width, height: 900, deviceScaleFactor: 1, mobile: false});
        await waitFor(`innerWidth === ${width} && document.documentElement.dataset.theme === '${visualMode}'`,
          'visual-policy viewport and theme ready');
        if (mode === 'orbit' && width === 360 &&
            await evaluate("document.querySelector('#mobile-nav-toggle')?.getAttribute('aria-expanded') !== 'true'")) {
          await evaluate('document.querySelector("#mobile-nav-toggle")?.click()');
        }
        if (mode === 'orbit') {
          await waitFor("document.querySelector('#primary-nav a[aria-current=page]')?.getClientRects().length > 0",
            'the selected sidebar link is visible after changing viewports');
        }
        await checkEdges(`${mode} ${visualMode} ${width}`);
        if (mode === 'orbit') {
          await send('Input.dispatchMouseEvent', {type: 'mouseMoved', x: width - 2, y: 898});
          await checkQuietNavigation(width);
          if (width === 360 && await evaluate("Boolean(document.querySelector('#mobile-nav-drawer')?.open)")) {
            await evaluate('document.querySelector("#close-nav-drawer").click()');
            await waitFor("!document.querySelector('#mobile-nav-drawer').open", 'mobile drawer closed before checking main controls');
          }
          await checkControlStates('#theme-toggle', 'theme button');
          await checkControlStates('#workspace-v18 select', 'workspace select');
          await checkDashboardRoutes(visualMode, width);
        } else {
          await checkControlStates('#theme-toggle', 'theme button');
          await checkControlStates('#unlock button', 'monitor Connect');
          await evaluate(`(() => {
            document.querySelector('#token').value = 'synthetic-invalid-visual-qa-token';
            document.querySelector('#unlock').requestSubmit();
          })()`);
          await waitFor(`document.querySelector('#message').innerText.includes('Access denied')
            && document.querySelector('#message').dataset.tone === 'error'
            && document.activeElement === document.querySelector('#token')`,
            'the actual failed bearer request shows a safe monitor error');
          await checkEdges(`monitor error ${visualMode} ${width}`);
        }
      }
    }
"""
