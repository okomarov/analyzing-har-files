# Exporting HAR files from browsers

## Chrome / Edge / Brave

1. Open DevTools (`F12` or `Cmd+Opt+I` / `Ctrl+Shift+I`)
2. Go to the **Network** tab
3. Ensure recording is active (red circle in top left)
4. Check **Preserve log** if you need to capture across navigations
5. Load or interact with the page
6. Right-click anywhere in the request list and select **Save all as HAR with content**

## Firefox

1. Open DevTools (`F12` or `Cmd+Opt+I` / `Ctrl+Shift+I`)
2. Go to the **Network** tab
3. Check **Persist Logs** if you need to capture across navigations
4. Load or interact with the page
5. Click the gear icon in the Network toolbar and select **Save All As HAR**

## Safari

1. Enable the Develop menu: Safari > Settings > Advanced > check **Show features for web developers**
2. Open Web Inspector (`Cmd+Opt+I`)
3. Go to the **Network** tab
4. Load or interact with the page
5. Click **Export** in the top right of the Network tab

## Tips

- **Clear the network log** before recording to avoid noise from previous requests
- **Disable cache** (checkbox in DevTools Network tab) for a clean cold-load capture
- **Hard refresh** (`Cmd+Shift+R` / `Ctrl+Shift+R`) to ensure nothing is served from cache
- **Compare captures** by exporting a HAR before and after a change, then using `--diff`
