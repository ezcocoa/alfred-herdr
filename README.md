# herdr Tab Switcher for Alfred

<img src="icon.png" alt="herdr Tab Switcher icon" width="96">

herdr Tab Switcher is an Alfred workflow that lets you search and switch between `herdr` tabs across your local machine and configured remote machines directly from Alfred. It also lets you send prompts directly to agents running inside tabs and jump immediately to tabs requiring attention.

This is an unofficial community project and is not affiliated with, endorsed by, or sponsored by herdr or Alfred.

![Alfred list of herdr tabs from the local machine and a remote machine](assets/images/search.svg)

*The images in this README are illustrations with sample data, not screenshots. Your Alfred theme will look different.*

## Features

- **Progressive tab listing**: Displays local tabs immediately without waiting for remote connections. Remote machine tabs are fetched asynchronously in the background, cached locally, and merged seamlessly using Alfred's `rerun` feature.
- **Multi-word search**: Filters tabs case-insensitively across tab names, workspace labels, machine names, and agent statuses.
- **Tab and machine switching**: Focuses target tabs using the `herdr tab focus` command, activates the Ghostty terminal running herdr, and navigates to the correct machine header when switching between local and remote machines.
- **Send prompt to agent**: Press `Tab` on any tab item to autocomplete `@<machine>/<tab_id> `, enter your prompt, and press `Enter` to dispatch it directly to the tab's agent in the background without switching focus.
- **Jump to recent alert (`hdr`)**: Instantly jumps to the most recent tab whose agent is in a `blocked` (waiting for input) or `done` state.

## Requirements

Ensure your system meets the following requirements before installing:

- macOS
- Alfred 5 with Powerpack
- `herdr` CLI (tested with version 0.9.1)
- Ghostty terminal with AppleScript support
- `/usr/bin/python3` (installed with the Xcode Command Line Tools)

## Build and install

To build the workflow package from source:

1. Clone or download the repository.
2. Run the build script:
   ```bash
   chmod +x build.sh
   ./build.sh
   ```
3. Open the generated workflow file to install it into Alfred:
   ```bash
   open dist/herdr-tabs.alfredworkflow
   ```

## Usage

### Search and switch tabs (`hd`)

1. Open Alfred and type `hd` followed by optional search terms.
   ```
   hd frontend
   hd build ops
   ```
2. Select a tab from the results list and press `Enter`.
   The workflow focuses the tab in `herdr` and brings the corresponding Ghostty window to the front.

### Send a prompt to an agent (`Tab`)

![Alfred prompt mode sending text to a tab's agent](assets/images/prompt.svg)

1. Open Alfred, type `hd`, and navigate to a tab in the list.
2. Press `Tab` to enter prompt mode.
   The input field populates with `@<machine>/<tab_id> `.
3. Type the prompt you want to send and press `Enter`.
   ```
   @Local/w1:t1 Run the integration test suite
   ```
4. The workflow dispatches the prompt to the tab's active agent via `herdr agent prompt` and displays a macOS notification with the result. Focus remains in your current window.

### Jump to recent alert (`hdr`)

![hdr flow from keyword to focused tab](assets/images/jump.svg)

1. Open Alfred and type `hdr`.
2. Press `Enter`.
   The workflow identifies the most recent tab with an agent in `blocked` (awaiting input) or `done` status, focuses it, and brings Ghostty to the front. If no alert tabs are found, a macOS notification informs you.

## Workflow variables

You can configure the following environment variables in the Alfred Workflow settings panel:

| Variable | Default value | Description |
| :--- | :--- | :--- |
| `HERDR_PATH` | `~/.local/bin/herdr` | Absolute or tilde path to the `herdr` CLI executable. |
| `PREFIX` | `ctrl+b` | Prefix key configured for herdr (for example, `ctrl+b` or `ctrl+a`). |
| `TIMEOUT_MS` | `5000` | Timeout in milliseconds for synchronous `herdr` CLI calls. |
| `HERDR_CACHE_TTL` | `10.0` | Cache time-to-live in seconds for remote machine tab data. |
| `HERDR_LOCK_TTL` | `15.0` | Timeout in seconds for background remote cache refresh locks. |
| `HERDR_RERUN_SECONDS` | `1.0` | Polling interval in seconds for Alfred's rerun while remote tabs refresh. |
| `HERDR_PROMPT_TIMEOUT_MS` | `5000` | Timeout in milliseconds when sending prompts to an agent. |

## Limitations

- **Remote machine screen switching**: Switching the visible screen to a remote machine sends key sequences to the `herdr` navigator and is NOT verified end-to-end.
- **Unverified live actions**: `hdr` alert jumping and real prompt delivery have not been verified in a live session.
- **Active overlay conflicts**: Key sequences sent to navigate between machines may misbehave if another `herdr` modal overlay or copy mode is open.
- **Ghostty dependency**: Window activation and keystroke automation rely on Ghostty's AppleScript dictionary and do not support other terminal emulators (such as Terminal.app or iTerm2).

## License

[MIT](LICENSE)
