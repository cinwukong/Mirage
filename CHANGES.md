# What's new in Mirage

Mirage shows the notes for a new version once, after it updates. Each version is a "## <version>" heading followed by
"- " lines, newest first.

## 3.14.1
- Checking for updates no longer keeps saying “Checking…” after it found one: it says the new version is ready to install.

## 3.14.0
- Less power while Mirage waits in the tray: the hologram sleeps until it's needed instead of waking 60 times a second, and the hidden window no longer gets the microphone level. Idle, Mirage now uses about a fifth of the processor time it did.
- Mirage's brain: when a newer engine build is ready, Settings offers to update it (about 750 MB). The brain keeps working until the new one is in place.
- Updates: going back to the previous version also puts back its packages, when they changed.

## 3.13.0
- Timers and reminders on Home: running timers count down under the orb, with your next reminder and a cancel button. When one rings, snooze it or mark it done there. Needs Calendar 1.1.0 (Mirage updates it by itself).
- Calendar 1.1.0: repeating reminders, like “remind me every Monday at 8 to take out the bins”: every day, weekdays, days of the week, every few days or weeks, or a day of the month. Missed ones are said once.
- Calendar 1.1.0: say “snooze” (10 minutes) or “snooze 20 minutes” within 5 minutes after something rings.
- Calendar 1.1.0: timers stay right when the clocks change, and “an hour and a half” is understood.

## 3.12.0
- Faster replies: Mirage starts talking as soon as its first sentence is written, instead of waiting for the whole answer. The line in the conversation grows along.
- Stop it any time: “mirage, stop” (or cancel, or never mind) while it thinks or talks, the new Stop button, or Esc in Mirage’s window. That also stops what it’s doing on your PC.
- A question asked while the brain is still waking up waits for it.
- Fixed: interrupting Mirage while it talked could crash it (pythonw.exe, Application Error).

## 3.11.0
- Hearing a Discord message read out works now. Until now it always said something went wrong.
- Adding or updating a skill tries again when Windows holds its folder for a moment.
- Under the hood: Mirage’s biggest file is split into seven, so later changes are safer. Nothing else is different.

## 3.10.1
- The brain no longer says it set a timer (or did anything else) when the skill for it isn’t added or is switched off. Mirage tells you which skill you need.
- The brain knows it can’t see the web: it says so, offers to open a search, and doesn’t claim to have read results.
- Something you forgot stays forgotten: Mirage doesn’t pick it up again from the chat it came from.
- “And in London?” after asking a skill something now makes sense to the brain.
- Your spoken or typed answer to a question shows in the conversation, and reminders added on Calendar’s page keep their capitals.
- Small fixes: a skill’s question survives a reload, names with å, ä and ö are matched properly, and a correction that’s refused doesn’t lose the old memory.

## 3.10.0
- Capitals stay: names in memories, to-dos, reminders, Discord messages and questions to the brain are kept as you said them.
- Checking for updates no longer runs into GitHub’s limit, and Install update can’t run twice.
- Removing Calendar asks whether to keep your to-dos, reminders and timers.
- A timer or reminder can’t ring twice any more, and a microphone that’s unplugged is noticed and opened again.
- Screen control no longer types or locks when you’re only asking a question.
- The brain asks before opening a web address that could carry your data, and doesn’t click when a window has moved or is covered.
- Skills only reach you after the tests have passed, and every package and download is fixed and checked.

## 3.9.1
- Saying “no” to a skill’s question now always reaches it. Before, “no” to sending a Discord message could leave the question open for a minute.
- Only a clear yes counts when Mirage asks before sending, deleting or buying: not “ok hold on”.
- Mirage asks before the brain clicks something it can’t read the name of, like buttons in Discord or games.
- “Forget about …” matches whole words, and asks first when more than one memory would go.
- What Mirage says is no longer kept as sound files, and the old ones are deleted. Messages it reads to you aren’t kept anywhere.
- The help report leaves out reminders and timers again (3.7.0 let them through).
- If the settings file gets damaged, Mirage goes back to the last good one and keeps the damaged file.

## 3.9.0
- Roblox Studio commands (playtest, stop, save, opening your games) and Quick facts are removed. With them gone, everything left under “Part of Mirage” is its core.

## 3.8.0
- New skill: Discord. Open DMs and channels, write messages, hear a DM read out, mute, deafen and join voice channels, all in Discord's own window.
- Before a message is sent, Mirage always asks out loud, with the words and the name Discord shows. Only a clear “yes” sends it.
- A DM is only read when you ask, and it isn't kept: not in the log, the chat history or the brain's memory.

## 3.7.0
- New skill: Calendar. Timers now have names (“set a pasta timer for 10 minutes”), tell you how long is left, can be cancelled, and keep running through a restart.
- Reminders on a weekday: “remind me friday at 3 to call mom”. If you leave out when, Mirage asks.
- Timers, reminders and the to-do list are no longer built in, so add Calendar on the Skills page to keep them. Your to-dos and reminders move over by themselves. They're on Calendar's pages now, not the Memory page.

## 3.6.0
- New skill: Weather. Today's and tomorrow's weather for your city, and now for any city you name (“weather in Paris”). Pick Celsius or Fahrenheit.
- Weather is no longer built in, so add Weather on the Skills page to keep it. Your city moves over by itself.

## 3.5.0
- New skill: Browser. It searches the web, opens sites by their address, plays YouTube, works your tabs (new, next, previous, back, forward, reload, reopen), and pauses or skips what plays in the browser.
- Searching, YouTube, the media keys and opening websites by address are no longer built in, so add Browser on the Skills page to keep them. Your own website names under Shortcuts still open without it.
- With Spotify added too, “play …” goes to Spotify and “play … on YouTube” to the browser.

## 3.4.0
- New skill: Screen control. It switches, snaps and moves windows, types for you, takes screenshots (saved in Pictures, Mirage), locks the PC, closes windows and tabs, and looks at your screen. A faint purple line glows at the screen's edges while I look or act.
- These are no longer built in, so add Screen control on the Skills page to keep them. It also replaces the "Use my mouse and keyboard" setting: with Screen control on, my brain can use your mouse and keyboard; without it, it can't.
- Typing now needs "type …"; "write …" goes to my brain, so "write a poem" gets a poem instead of being typed.

## 3.3.0
- New skill: Spotify. It plays your saved playlists and anything you ask for (“play lofi beats”), and pauses, skips, shuffles, repeats and likes by voice. It uses the Spotify app itself, no Spotify login.
- Spotify is no longer built in, so add the Spotify skill on the Skills page to keep it. Your saved playlists move into it by themselves (Skills, Spotify, Saved playlists).
- Without the Spotify skill, “play …” plays on YouTube, as before.
- When you name a game, “play” opens the game even while Spotify is in front.

## 3.2.0
- Skills are here. Add only what you use from the Skills page; each skill updates by itself, separately from me.
- The first skill is App opening. It opens any app or game by name, even half-said or misheard (“open uhh this cord” opens Discord), finds Store apps and Steam and Epic games too, and “play” opens a game. When two apps fit, it asks once and remembers. Give apps nicknames on its Apps page.
- Opening apps is no longer built in, so add App opening to keep it: I offer it once now, and it's always on the Skills page. Your own app names under Shortcuts and opening websites still work as before.
- When two skills could do the same thing, I ask you once which one and remember it. If a skill you haven't added would do what you asked, I tell you.

## 3.1.0
- A new look: calm dark purple, with gold only where it matters, clearer text and new fonts.
- Home has a big status pill with the microphone button next to it, a small orb that only moves while I listen, think or speak, suggestions, and a "Quiet for an hour" button.
- Five places in the menu: Home, Memory, Skills, Shortcuts and Settings. The new Skills page lets you switch what I can do on and off, with each one's settings.
- Settings are in four groups, with a search box. Each setting has a short name, and a "?" shows more about it.
- Making a shortcut is easier: press New shortcut, type or say the phrase, pick what it does, try it, then save it.
- Memory has three tabs: Things I remember, Past chats, and Calendar for your reminders and to-dos. Delete buttons are always visible.
- The corner hologram matches the new look, and its subtitles sit on a dark panel so they're easy to read on any background.

## 3.0.4
- Test results (the microphone test, testing the brain, update progress) now show in a box under the setting, instead of squeezing the setting's name into a narrow column.

## 3.0.3
- What I remember about you and your to-do list now live inside Mirage, on the Memory page, instead of in notes. I brought over what was already in your notes; the notes themselves are left as they were.
- Obsidian is no longer used: the notes-folder setting, "Open in Obsidian", the daily log notes and the link tools are gone. Your chat history still lets me look back at what we said.

## 3.0.2
- Subtitles now follow my voice sentence by sentence and scroll, so long replies are never cut off.
- Updates show a progress bar, and this note tells you what changed.
- A new Diagnostics page under Settings: test your microphone, see your graphics card, memory and my brain's status, and copy a report (without what you've said) when you need help.

## 3.0.1
- Safer: opening apps never goes through the command line, and I ask before typing into a terminal.
- Updates come only from published releases, are checked before they're installed, and roll back by themselves if the new version doesn't start.
- Downloads of my voice, hearing and brain are checked, so a broken download is never installed.
- The Claude Code "Log in" button works again.
