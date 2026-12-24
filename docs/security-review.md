# Q2 Pod security review

**[Q2 Pod 2.0.8](https://github.com/DiamondBond/q2-pod/releases/tag/2.0.8)** · [Source at 3e91ffe](https://github.com/DiamondBond/q2-pod/tree/3e91ffef5101a615fbe0fbfd2a975ca8e0f25feb) · 24 December 2026

The downloaded `update.tar` matched GitHub’s SHA-256 for 2.0.8. With Wi-Fi connected, the player checks GitHub for updates by default. You can switch those checks off. Card apps can read and change files on the card, including saved logins. Install only apps you trust.

OpenAI Codex performed this AI-assisted review at the maintainer’s request. It covers the release file, selected Q2 Pod source code, documentation and tests. It provides no independent audit, manufacturer approval or radio certification.

## Check your download

For **2.0.8 only**, the [release file](https://github.com/DiamondBond/q2-pod/releases/download/2.0.8/update.tar) is **52,459,520 bytes**. Its SHA-256 is

```text
25bea362a862acc64adbae4f7ada787efb5f33203886422d8d07b9e782f7a929
```

Before copying the file to the card, open a terminal in the download folder and run the command for your computer.

| System | Command |
| --- | --- |
| Windows PowerShell | `Get-FileHash .\update.tar -Algorithm SHA256` |
| macOS | `shasum -a 256 update.tar` |
| Linux | `sha256sum update.tar` |

Compare all 64 characters, ignoring upper and lower case. **If they differ, do not install the file.** Check the version and download it again from the release page. For other versions, use the SHA-256 for `update.tar` on the [matching release](https://github.com/DiamondBond/q2-pod/releases).

GitHub hosts both the file and its [digest](https://api.github.com/repos/DiamondBond/q2-pod/releases/tags/2.0.8). A match shows that the bytes agree with the published file. It cannot establish who built it, whether it was built from the linked source or whether it is safe to run.

## What the player does

| Feature | What happens in 2.0.8 | What you can do |
| --- | --- | --- |
| [Update notifications](https://github.com/DiamondBond/q2-pod/blob/2.0.8/patch/netupdate.c#L1045-L1092) | On an existing Wi-Fi connection, the player asks GitHub for the latest release tag. During a session it waits a day after a successful check or an hour after a failure. The notice itself downloads no firmware. | Turn off **System settings → System Update → Update Notifications** to stop future background checks. Manual updates still work. |
| [Network update](https://github.com/DiamondBond/q2-pod/blob/2.0.8/patch/netupdate.c#L831-L914) | The player gets the size and SHA-256 for one release from GitHub, downloads that version and reads the file back. Both values must match before it renames the temporary file to `update.tar`. | For a manual card update, check the file yourself using the steps above. |
| [Listening history](https://github.com/DiamondBond/q2-pod/blob/2.0.8/docs/internals.md#scrobbling) | The player logs eligible listens on the card. Linking Last.fm starts an upload. You can upload track details and listening times to Last.fm or ListenBrainz manually or enable automatic uploads. | **System settings → Network Services → Private Session** skips new entries until you switch it off or restart. Local play counts and uploads of previously logged listens can continue. |
| [Saved accounts](https://github.com/DiamondBond/q2-pod/blob/2.0.8/docs/manual/guide.html#L1099-L1152) | The default card file `.q2/data/scrobble.ini` can hold a Last.fm session key or ListenBrainz token in plain text. | Keep the card and backups private. If the card is lost, revoke affected access with the service. |
| [Wi-Fi File Transfer](https://github.com/DiamondBond/q2-pod/blob/2.0.8/docs/manual/guide.html#L449-L455) | Opening the transfer page lets a browser on the local network work with files on the card. | Use a trusted network or copy music over USB. |
| [Card apps](https://github.com/DiamondBond/q2-pod/blob/2.0.8/SECURITY.md#card-apps-are-trusted-code) | Apps share the card. An app can request full system privileges. This applies to both App Store and manually installed apps. | Check the publisher before installing. Back up important files and keep account details out of public bug reports. |

## Evidence and limits

Codex downloaded the published 2.0.8 asset and calculated its SHA-256 with `sha256sum`. It matched the value in GitHub’s release metadata. Codex also checked the tagged [update code](https://github.com/DiamondBond/q2-pod/blob/2.0.8/patch/netupdate.c) and ran 18 cases from the [update tests](https://github.com/DiamondBond/q2-pod/blob/2.0.8/test/fw/test_netupdate.py) on a computer. All passed. The tests used simulated transfers and storage to check the release selection, file size, digest, notification switch and timing. The other rows above summarize the linked documentation.

The review did not rebuild the published binary, trace traffic on a Q2, examine all network features or assess Shanling’s proprietary firmware, third-party apps or external services. It applies only to the file and version above.

<details>
<summary>Repeat the 18 checks on a computer</summary>

Use [the 2.0.8 source](https://github.com/DiamondBond/q2-pod/tree/2.0.8) and the [host test setup](https://github.com/DiamondBond/q2-pod/blob/2.0.8/docs/building.md#without-a-q2-or-stock-zip). From the repository root, run

```sh
python3 -m pytest -q \
  test/fw/test_netupdate.py::test_the_tar_s_size_and_digest_by_its_name \
  test/fw/test_netupdate.py::test_a_newer_tag_is_checked_against_its_release_and_renamed_once_whole \
  test/fw/test_netupdate.py::test_one_wrong_byte_is_never_named_update_tar \
  test/fw/test_netupdate.py::test_a_tar_of_another_size_than_the_release_says_is_bad \
  test/fw/test_netupdate.py::test_a_release_that_doesnt_say_what_its_tar_is_downloads_nothing \
  test/fw/test_netupdate.py::test_a_download_follows_redirects_to_its_file_and_verifies \
  test/fw/test_netupdate.py::test_a_newer_release_is_told_once_on_home \
  test/fw/test_netupdate.py::test_remind_daily_off_checks_nothing_tells_nothing_and_takes_back_the_tag \
  test/fw/test_netupdate.py::test_no_check_without_wi_fi_or_while_a_press_downloads \
  test/fw/test_netupdate.py::test_a_check_that_fails_is_tried_an_hour_later_one_that_worked_a_day
```

</details>

For each new review, record the version, commit, file digest, date, reviewer, checks and limits. Revisit the report when updates, network access, account storage or app permissions change. [Previous revisions](https://github.com/DiamondBond/q2-pod/commits/main/docs/security-review.md) remain available.

[Report a security problem privately](../SECURITY.md).
