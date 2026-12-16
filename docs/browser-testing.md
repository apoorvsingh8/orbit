# Browser testing with Codex or Claude Code

Use an existing browser and the project's documented development or preview command. Choose a local URL or an explicitly authorized test environment and use synthetic data. If a browser tool is available in your agent, use it with the selected tab or a dedicated test tab. Otherwise, the operator can perform the steps in their browser and share the observations. This guide uses the browser's built-in controls and the project's existing test tools.

## Copy into Codex or Claude Code

```text
Read docs/browser-testing.md in the active Project OS toolkit. Use the existing browser in this session to verify [URL or app route] for [acceptance criteria]. Use synthetic data. Check the requested desktop and mobile viewports and both orientations where relevant. Exercise the workflow, check its outcome after reload, and capture a screenshot of each important state. Report measured viewport dimensions, browser and version, steps, expected and observed results, and evidence paths. If direct browser access is unavailable, provide the manual steps and mark the browser checks pending. Keep this run to testing and evidence.
```

Paste it into the selected project in Codex or into Claude Code in the same project. If the project-local skill is selected, it can locate the bundled guide from the durable setup receipt or `PROJECT-OS.md`.

## Run the checks

1. Read the repository's setup and test commands. Reuse a running development instance or start the documented command with test configuration on loopback. Check the exact landing route. If `curl` is already available, this command checks the HTTP response. Browser steps are a separate check.

   ```sh
   base_url='http://127.0.0.1:3000'
   curl --noproxy 127.0.0.1 --fail --show-error --silent --output /dev/null \
     --write-out 'HTTP %{http_code}\n' "$base_url/"
   ```

   Set the URL and port from the running app. This shell example is for macOS or Linux. In Windows PowerShell use `curl.exe` with `--output NUL`, or open the local URL in the browser.
2. Record the browser and version. Start with its ordinary desktop viewport. Confirm the route renders, complete the core interaction, check expected validation and error behavior, and reload if state is expected to persist. Review visible browser console errors and failed requests related to the tested flow. Use an existing browser test suite if the project provides one.
3. Use the browser's responsive mode to test product breakpoints. In Chrome DevTools, use the device toolbar and choose **Responsive** to set the dimensions. For a first pass with no project matrix, try `1440 × 900` desktop, `390 × 844` mobile portrait, and `844 × 390` mobile landscape, in CSS pixels. Use rotation where the browser supports it or set dimensions explicitly. After changing orientation, recheck the current state, scrolling, controls and focus. Test keyboard and touch interactions when supported by the selected surface. [Chrome DevTools device mode](https://developer.chrome.com/docs/devtools/device-mode)
4. At each viewport, inspect content, menus, and dialogs for clipping, unexpected horizontal scrolling, and controls covered by fixed headers or footers. Measure actual layout dimensions in DevTools if available. This read-only expression records the browser measurements.

   ```js
   ({
     viewport: [window.innerWidth, window.innerHeight],
     visualViewport: window.visualViewport
       ? [window.visualViewport.width, window.visualViewport.height]
       : null,
     cssOrientation: matchMedia("(orientation: portrait)").matches ? "portrait" : "landscape",
     dpr: window.devicePixelRatio,
     pageWidth: document.documentElement.scrollWidth,
     clientWidth: document.documentElement.clientWidth,
   })
   ```

5. Save screenshots of the important states. In Chrome's device toolbar, open **More options** and choose **Capture screenshot**. Record the route, data setup, browser, actual CSS dimensions, device pixel ratio, and orientation alongside each capture. Record evidence about the action's outcome, such as a visible confirmation and the same state after reload. Redact account information and unrelated tabs or notifications. Store screenshots and notes in the workspace's agreed evidence folder. Stop only a test server you started for this run. [Chrome screenshot controls](https://developer.chrome.com/docs/devtools/device-mode)

## Record acceptance

For each check, write `pass`, `fail`, or `pending` alongside the input, expected result, observed result, and local evidence path. Report responsive emulation, a real browser interaction, an HTTP check and a native-device check by the surface actually observed. Use the [iOS Simulator guide](ios-simulator-testing.md) for native app rotation, safe-area, and size-class checks.
