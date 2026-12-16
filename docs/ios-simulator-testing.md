# iOS Simulator testing with Codex or Claude Code

Use macOS with Xcode, an installed compatible iOS Simulator runtime, and an authorized simulator for this run. Identify the app workspace or project, scheme, and bundle identifier from the repository. Use the existing test targets and synthetic data. Keep physical devices, distribution signing, and account settings outside this test.

## Copy into Codex or Claude Code

```text
Read docs/ios-simulator-testing.md in the active Project OS toolkit. Test [project/workspace and scheme] on [simulator model and iOS version] for [acceptance criteria]. Use the selected test simulator and synthetic data. Build, install, launch, then exercise the actual screen in portrait and landscape where the app supports them. Record observed app window bounds in points, safe-area insets, size classes, orientation and scale when available, and capture screenshots of the active display. If a measurement or interaction is unavailable, mark that check pending. Report build, launch and functional results separately. Keep this run to simulator testing and evidence.
```

Paste it into the selected project in Codex or Claude Code. Use Simulator or Device Hub directly if your agent has access. An operator can perform UI steps and share observations when the agent has terminal access only. [Running on simulated devices](https://developer.apple.com/documentation/xcode/running-your-app-on-simulated-or-physical-devices)

## Select and build

Run the read-only preflight commands from the project directory. Record the Xcode version, target runtime and exact simulator UUID. In Xcode select the same simulator as the scheme destination. Use the terminal commands below if the project documents a compatible command-line build. [Xcode command-line tool reference](https://developer.apple.com/documentation/xcode/xcode-command-line-tool-reference)

```sh
xcodebuild -version
xcodebuild -list -workspace 'App.xcworkspace'
xcrun simctl list devices available
```

Replace `-workspace 'App.xcworkspace'` with `-project 'App.xcodeproj'` for a project-only build. Prefer the repository's own build command if it already sets up dependencies or simulator-specific flags. Boot the selected simulator using Simulator or Device Hub before running `bootstatus`. Use a fresh evidence directory. Substitute the scheme and device UUID.

```sh
workspace='App.xcworkspace'
scheme='App'
device_id='REPLACE-WITH-TEST-SIMULATOR-UUID'
evidence_dir="$(mktemp -d "${TMPDIR:-/tmp}/project-os-ios-qa.XXXXXX")"

xcrun simctl bootstatus "$device_id"
xcodebuild -workspace "$workspace" -scheme "$scheme" \
  -destination "platform=iOS Simulator,id=$device_id" \
  -derivedDataPath "$evidence_dir/DerivedData" \
  -resultBundlePath "$evidence_dir/build.xcresult" build
```

If you use Xcode's **Run** action with the selected simulator, Xcode handles installation and launch. For terminal installation, use the actual simulator build's `.app` path and its bundle identifier. Capture the screenshot after navigating to the tested state. Choose distinct filenames for portrait and landscape.

```sh
app_path="$evidence_dir/DerivedData/Build/Products/Debug-iphonesimulator/App.app"
bundle_id='com.example.App'
xcrun simctl install "$device_id" "$app_path"
xcrun simctl launch "$device_id" "$bundle_id"
xcrun simctl io "$device_id" screenshot "$evidence_dir/portrait.png"
```

If the project has an applicable test target, run it using the same scheme, destination, and derived-data path, with a new result bundle. Run only targets that use the selected test destination and synthetic fixtures. [Capturing Simulator screenshots](https://developer.apple.com/documentation/xcode/capturing-screenshots-and-videos-from-devices)

```sh
xcodebuild -workspace "$workspace" -scheme "$scheme" \
  -destination "platform=iOS Simulator,id=$device_id" \
  -derivedDataPath "$evidence_dir/DerivedData" \
  -resultBundlePath "$evidence_dir/tests.xcresult" \
  -parallel-testing-enabled NO test
```

## Verify the actual app in both orientations

1. In portrait, open the exact screen and perform the core interaction with test data. Record expected and observed results. Check scrolling, navigation, keyboard overlap, safe-area coverage and persistence when relevant.
2. Rotate the selected simulator in its UI, using Simulator's orientation controls or Device Hub's rotate controls. Watch the app settle. Confirm the screen still presents the intended content and interactive controls, then repeat the change back to portrait to check state continuity. If the app or screen is portrait-only by design, record the orientation policy and observed behavior. [Device Hub interaction controls](https://developer.apple.com/documentation/xcode/interacting-with-your-app-in-device-hub)
3. Capture the app's active display at each posture. If the simulated device has multiple displays, use the existing app diagnostics or test evidence to establish which display hosts the app. Use the simulator's display-aware capture control for that display. With Xcode versions that expose the `--display` flag in `xcrun simctl help io`, use the observed display identifier with `xcrun simctl io "$device_id" screenshot --display="$display_id" "$evidence_dir/landscape.png"`. A screenshot and the app's observed geometry establish what rendered after the rotation or posture change.
4. For each capture, record **app window width × height in points**, **safe-area top, right, bottom and left insets in points**, **horizontal and vertical size classes**, **observed orientation**, and **display scale**. Use an existing app diagnostic overlay, debugger inspection of the active window, or an existing UI test that actually records those values. Record the method and label any unavailable field `pending`. Screenshot pixel dimensions and simulator model metadata can be recorded as additional evidence.

## Record acceptance

Report the selected simulator, runtime, Xcode version, build or revision, and exact screen. Distinguish build, installation, foreground launch, interaction, orientation, geometry, and test-target results. Use `pass`, `fail`, or `pending` per check and list the screenshot or `.xcresult` path and any specific blocker. A simulator boot failure or missing probe is an environment or evidence gap. Keep synthetic evidence in the agreed workspace folder, and leave shared simulators and other test sessions alone.
