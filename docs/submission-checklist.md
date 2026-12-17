# Submission checklist (demonstration track)

## Deliverables

- [ ] Paper within the page limit of the call (system description,
      references, setup/requirements), template of the call.
- [ ] Video of at most 5 minutes (storyboard: [demo-video.md](demo-video.md)).
- [ ] Results table regenerated with the release (`make batch seeds=10
      regimes=all`, [results.md](results.md)).
- [ ] Link to the code or artifact, if the call asks for one.

## Anonymity (if the call requires it)

- [ ] Check the call: which items must be anonymous (paper, video, code).
- [ ] Put the terms that identify authors or employers in
      `.anonymity-terms` (git-ignored) and run `make anonymity`: no findings
      in tracked files and recordings.
- [ ] Private addresses: the LLM endpoint in
      `services/llm-gateway/config/models/*.yaml` is internal; publish with
      a placeholder and set `LLM_BASE_URL` in `.env` instead.
- [ ] Share code without history (`git archive --format=zip v1.0.0`) or
      through an anonymising service; commit metadata names the authors.
- [ ] Video: no names, logos or internal hostnames on screen (browser
      profile, terminal prompt, Grafana title).
- [ ] The repository name and title must not repeat the title of another
      anonymous submission of the same authors.

## Technical

- [ ] `make check` passes (lint, types, tests).
- [ ] Fresh clone: `make setup && make up && make health && make smoke`.
- [ ] Offline replay works on the presentation laptop: `make replay-local`
      with the recordings from `make bundle`.
- [ ] Dates: submit at least one day before the deadline; keep the
      confirmation e-mail.
