# Spotify desktop keyboard shortcuts (for the Spotify skill)

Source: Spotify's own support page, https://support.spotify.com/us/article/keyboard-shortcuts/ (read 2026-11-28).

| Action | Windows shortcut | Used by the skill |
|---|---|---|
| Play/Pause | Space | No: the media key works without bringing Spotify to the front |
| Next / previous | (page lists arrow keys) | No: the media keys, same reason |
| Shuffle | Ctrl + S | Yes |
| Repeat | Ctrl + R | Yes |
| Like/Dislike Song | Alt + Shift + B | Yes (it toggles: pressing it on a liked song unlikes it) |
| Open Search | Ctrl + K | No: `spotify:search:<words>` links open search directly |
| Go to Now Playing | Alt + Shift + J | No |
| Volume | not listed | Windows' volume keys instead |

Shortcuts only reach Spotify when its window is in front, so the skill brings it forward for the key press and then
puts back the window you were using. No Spotify login is involved anywhere (the owner's choice: keyboard and links only).
