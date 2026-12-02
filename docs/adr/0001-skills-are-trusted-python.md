# Skills are trusted Python, checked by checksum, not sandboxed

Skills need real code (App opening scans launchers; later skills drive Spotify and Discord), so a skill is Python that
runs inside Mirage with the same rights as Mirage. Only the owner writes skills, they come from the `skills/` folder of
the Mirage repo, and every file is checked against the SHA-256 in the index before it is installed. That stops broken or
tampered downloads, but it is not a sandbox: the safety checks a skill goes through (the helpers) are a convention for
the owner's own code, not a wall. Signing was considered and dropped by the owner (nobody else can push to the repo);
data-only skills were rejected because they can't scan apps or drive windows. Unlike Mirage itself (released versions only), skills are served from the repo's skills-live branch, which the build updates from main only after the tests pass, and
update themselves when Mirage starts, so the owner publishes a skill by rebuilding the index and pushing.
