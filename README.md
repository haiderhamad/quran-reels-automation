# Quran Reels Automation

Create vertical Quran recitation videos with Arabic text, English or German subtitles (or both), and screened nature footage. Preview the layout on your computer or connect your own accounts to publish through Buffer.

**[Try the local preview](#try-the-subtitle-preview)** · **[Set up your own installation](#run-it-with-your-own-accounts)**

## Example Reel

<div align="center">

https://github.com/user-attachments/assets/1faa36a2-a88e-4f55-8c51-f2e6196a96e6

</div>

Al-Baqarah 2:45, recited by Yasser Al-Dosari. [Original Instagram post](https://www.instagram.com/p/DgDFWHODmsi/)

<a id="get-the-code"></a>

## Try the subtitle preview

Install **Node.js 22** with npm. From a terminal with Git, run:

```sh
git clone https://github.com/haiderhamad/quran-reels-automation.git
cd quran-reels-automation/apps/dashboard
npm ci
npm run dev
```

Open [the subtitle preview](http://127.0.0.1:3000/preview-qa#reel-preview). It shows complete ayahs from the approved catalog. Choose **3 Lines** to see how a longer ayah fits. You can try this without an account, database or API keys.

<details>
<summary>Using a ZIP or a different port?</summary>

On GitHub choose **Code → Download ZIP**, extract it and open a terminal in `apps/dashboard`. Run `npm ci` and `npm run dev`. If the terminal shows a port other than 3000, open that port with the same `/preview-qa#reel-preview` path. Press **Ctrl+C** to stop the preview.

</details>

## Run it with your own accounts

1. [Create a private installation](docs/PUBLIC_SETUP.md#create-the-private-installation) and [set up your admin login](DEPLOYMENT.md#create-your-first-admin-login). Connect an [empty Supabase database](DEPLOYMENT.md#fresh-database) and save your settings with automation off.
2. [Connect the source and storage accounts](docs/PUBLIC_SETUP.md#accounts-and-opt-ins), then [qualify a background clip](docs/PUBLIC_SETUP.md#build-a-background-pool).
3. [Generate your first private MP4](docs/PUBLIC_SETUP.md#from-the-first-mp4-to-buffer) with `run_kind=test`. Open the video in your B2 bucket and check the audio and subtitles.
4. When you have reuse permission and want to publish, follow the **Buffer** steps in the same walkthrough. Verify Facebook and Instagram separately before [enabling the schedule](DEPLOYMENT.md#scheduler).

## How a Reel gets made

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/diagrams/quran-reels-architecture.svg">
  <img src="docs/diagrams/reel-workflow.gif" alt="Left-to-right Reel workflow. The dashboard starts the worker, verified sources feed the renderer, and the private MP4 goes to B2. When publishing is enabled, Buffer sends it to Facebook and Instagram and Supabase records each outcome.">
</picture>

Follow the solid arrows to the private MP4 in Backblaze B2. The dashed amber route continues through Buffer when publishing is enabled.

[Open the interactive architecture map](docs/diagrams/reel-workflow-animated.html) · [Full-size still diagram](docs/diagrams/quran-reels-architecture.svg) · [Architecture details](ARCHITECTURE.md)

After cloning, open `docs/diagrams/reel-workflow-animated.html` in a browser to explore generation, delivery and background screening. Use the **Still / Live** control to toggle motion.

## Inside the dashboard

**Overview** shows the schedule, channel status and controls for testing or publishing. This example shows a fresh installation with accounts disconnected.

[![Operations Overview showing automation paused, Facebook and Instagram connection status, and the controls for a private test, publishing and background discovery.](docs/images/dashboard-overview.webp)](docs/images/dashboard-overview.webp)

**Background Pool** shows which clips are ready and which are still in the safety queue. The example below uses demo data. With screening enabled, GitHub Actions checks up to three candidates every two hours. [Set up background screening](docs/PUBLIC_SETUP.md#build-a-background-pool)

[![Background Pool showing 100 ready clips, their usage breakdown, and a separate safety queue with 30 clips waiting and one being checked.](docs/images/dashboard-background-pool.webp)](docs/images/dashboard-background-pool.webp)

**Settings → Subtitle & Visual Style** controls languages, type size and spacing. Automatic English and German wrap at the selected size. If the usual phrase plan cannot fit, the Worker measures a complete ayah against the space available below the surah header and above any footnotes. It can reduce Arabic font size within the supported range. The default Arabic setting can use up to three measured lines. Saved English limits of one or two lines remain strict. The Dashboard shows a fixed sample at the selected sizes.

[![Subtitle settings and the Al-Baqarah 2:43 layout preview in Arabic, English and German.](docs/images/dashboard-subtitle-settings.webp)](docs/images/dashboard-subtitle-settings.webp)

<details>
<summary>See the preview on a phone</summary>

<img src="docs/images/subtitle-preview.png" width="270" alt="Mobile layout preview showing Al-Baqarah 2:112 on three Arabic lines and the line-limit warning.">

</details>

## Run the developer checks

Install Python 3.12, Fontconfig, libass and an FFmpeg build with libass subtitle support. Run these commands from the repository root on macOS or Linux. The CV fetch downloads three pinned OpenCV models for background screening.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python scripts/fetch_fonts.py --offline
python scripts/fetch_cv_models.py
python scripts/run_python_tests.py --fail-on-skip
python scripts/check_repository_safety.py
```

From `apps/dashboard`, run `npm ci`, `npm test` and `npm run build` to check the web app.

Use the [local panel review guide](docs/PUBLIC_SETUP.md#review-a-proposal-or-render-the-approved-panels-locally) to review Al-Baqarah 2:20 or 2:25 on your computer.

## License and contributions

Eligible original software is distributed under the [Apache License 2.0](LICENSE). The bundled fonts and attributed editorial selection carry their own terms. [Third-party notices](THIRD_PARTY_NOTICES.md) · [Contributing](CONTRIBUTING.md) · [Security reporting](SECURITY.md)
