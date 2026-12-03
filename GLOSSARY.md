# Mirage

A voice assistant for one Windows PC. Its core talks, listens, remembers and runs your shortcuts; everything else it can
do comes from skills you add.

## Skills

**Skill**:
An add-on that teaches Mirage to work with one app or area (App opening, Spotify, Calendar…). Only the owner makes
skills; you add them from the Skills page.
_Avoid_: plugin, extension, ability. (Older code calls Mirage's built-in helper functions "skills": that is not this.)

**Catalog**:
The list of skills that can be added, with each one's version and summary.
_Avoid_: store (the Skills page section that shows the catalog), marketplace

**Index**:
The file in the `skills/` folder of the Mirage repo that is the catalog, with a checksum for every file of every skill.

**Installed skill**:
A skill that has been added to this PC. It can be switched on or off without removing it.
_Avoid_: enabled skill (on/off is a separate fact)

**Built-in**:
A group of commands Mirage still has inside itself until a skill takes it over. Since 3.9 only the core is left.
_Avoid_: default skill, core skill

**Core**:
What Mirage does with no skills at all: talking, listening, memory, your shortcuts, settings and updates.

**Picker**:
The step that offers the catalog with tick boxes: in the first-run setup, and once for existing users after the
update that brought skills.

**Import**:
A skill taking over one of Mirage's own settings when it's added, once (Spotify takes your saved playlists).
_Avoid_: migration

**Home item**:
Something a skill shows on the strip under the orb: a running timer, the next reminder, what just rang. Skills offer them
as data (`home()`); the page draws them.
_Avoid_: widget, card

## Commands

**Command**:
One thing you say to Mirage after the wake word, like "open discord".

**Claim**:
A skill saying it can carry out a command, and how sure it is.

**Owner**:
The one skill that carries out a command. When several skills claim the same command, the app you named wins (saying
the skill's app, or a game or app named exactly), then the app you're using, then the surest claim; otherwise Mirage asks you once and remembers your answer for that kind of
command ("play …", "pause").
_Avoid_: handler, winner

**Helpers**:
The fixed set of things Mirage lets a skill do: talk, ask you something, start an app, open a link, press a media
key or keys in its own app, work in its own app's window, use the screen and windows (Screen control only), let the brain pick from a list, keep its settings and write to the log.
_Avoid_: SDK, API

**Tool**:
Something the brain can ask Mirage to do while answering, like opening an app. The local brain is offered a skill's
tools only when that skill's app is named or in front, or when opening things is the skill's whole job (App opening);
Claude, which keeps one long session, is offered every added skill's tools.

**Suggestion**:
Mirage telling you that a skill you haven't added would do what you asked. It never adds one by itself.

## Apps

**Nickname**:
Your own name for an app or game, which Mirage then also answers to ("mc" for Minecraft).
_Avoid_: alias (Windows uses that word for Store app aliases)
