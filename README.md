# Halo

A Windows companion for the music you play, inspired by ambient music lighting and desktop lyrics. It follows **Spotify**, a browser tab (Spotify or Apple Music on the web, YouTube, YouTube Music) or a music app. Independent software; not affiliated with Spotify, Apple, Google, Lumn or Verci.

> **Version:** this guide describes **Halo 0.14.0**. Since 0.6.0 Halo has been the **Gallery wall** design; 0.4.0 and 0.5.0 used a dark glass window with a sidebar, with the same pages and settings.

## Download for Windows

### [Download Halo for Windows (.zip)](https://github.com/lmaoitsatharv/halo/releases/latest/download/Halo-Windows-x64.zip)

Windows 10 (1809+) or Windows 11 · 64-bit · Portable · No Python or GitHub account needed

1. Click **Download Halo for Windows** above and save **Halo-Windows-x64.zip**.
2. Right-click the downloaded ZIP → **Extract All…** → **Extract**.
3. Open the extracted **Halo** folder and double-click **Halo.exe** (Windows may show it as **Halo**, type **Application**).
4. Play a song: in the **Spotify** app, in a browser, or in a music app. Choose **Settings** at the top right to customize Halo.

Keep **Halo.exe**, **_internal** and **licenses** together in the extracted folder. Run the app from that folder, after extraction. No installation is needed. To quit completely, right-click the Halo icon in the system tray → **Quit Halo**.

**Updating.** From 0.7.0 on, Halo updates itself: it checks GitHub's releases when it starts and every six hours, downloads a new version in the background and asks before installing it (**Update now** or **Later**). While a downloaded update waits, a red dot sits on the **Settings** key. **Update history**, in **Settings → General → Updates** and the tray menu, lists every version with its date and one line about it. Halo then closes, puts the new version in place and opens again; if the new version doesn't start, Halo puts the old one back. Your preferences are kept separately in Windows and are not touched. Turn the checks off in **Settings → General → Updates**, or use **Check now** there or **Check for updates** in the tray menu. Halo updates itself only when its folder can be changed without administrator rights; otherwise, download the new ZIP as before.

**Coming from 0.6.0 or earlier?** Those versions can't update themselves, so download the latest version once by hand: quit Halo from its tray icon, extract the new ZIP into a fresh folder, then open the new **Halo.exe**. Your preferences carry over.

[Website](https://halo-music-companion.vercel.app) · [All releases and checksums](https://github.com/lmaoitsatharv/halo/releases) · [Troubleshooting](#troubleshooting)

![Halo's Listening page on the light wall, playing its original visual demo](docs/images/halo-desktop.png)

## What's new in 0.14.0

- **Vinyl, made again.** A turntable on a desk in the evening. Your cover stands beside it and turns on the record's label, and the lamp and the lights take the cover's colours. The lyrics come into focus on the wall as they are sung, the song's name is handwritten on a note, and the frame holds the cover you played before. Vinyl has its own lettering, so **Lyric style** is not in the menu there.
- **Lyrics from more places.** Halo now asks [Unison](https://docs.betterlyrics.org/unison) and [lrc.red](https://lrc.red) (formerly BiniLyrics) together with LRCLIB for every song, so more songs have lyrics and more of them are timed word by word. Lyrics from those two name their source beside the words and as the last line.
- **Better matching.** Songs whose artists or film are written differently in the lyrics library are found now, when the length agrees.
- **Orbit, made again.** Two lights, one in each of your song's colours, circle the screen. They sweep fast and close along the bottom, then slow and shrink over the top. Aura is unchanged.
- **Deep space and Horizon:** the cover and the song's name stand in the bottom left corner, beside the player.
- **Listening:** a new card for the song's name, in glass that catches the light of the cover.
- **Smooth scrolling** on every page and list. **Reduce motion** turns it off.

## In 0.13.0

- **Equalizer, a new light.** Little stacks of light jump with the music, bass at the bottom of the screen and treble at the top. Choosing it turns on **React to audio**; choosing another light puts that back as it was.
- **Fireflies, a new light.** Tiny lights drift around the edge on their own, then gather and pulse together on the beat.
- **Eclipse, a new light.** The thin, bright edge of the sun, with flares that burst out on loud moments.
- **Storm, a new light.** Dark clouds light up from inside on the beat, with a lightning bolt on the biggest hits. It keeps to under three flashes a second, and shows no lightning under **Reduce motion**.
- **Gallery leaves.** If you had this room selected, Halo opens Listening room.

Choose the lights in **Lighting**, or in Immersive's **Lighting ›** menu.

## In 0.12.0

- **Poster wall, a new Immersive room.** Your cover is pasted up on a street wall at night. Every song goes up over the last one, and strips tear off as it plays, showing the covers of the songs before it.
- **Cassette, a new Immersive room.** A clear tape with your cover on its label. The reels turn, and the tape winds across from one to the other as the song goes on.
- **Deep space, a new Immersive room.** A ringed planet made of your cover, drifting in a nebula. Its sun rises from behind it as the song goes on.
- **Cinema** gives the whole screen to the lyrics, in every style. The player and the song's credits fade away together and come back when you move the mouse.
- **Gallery, made again.** An exhibition made from your cover: it hangs large and lit, and you walk on to the next picture as the song goes on. It is in **Modes**.
- **Tidier menus.** Rooms and lyric styles stand in groups, in Immersive's menu and in **Modes**. **Background** is a list now (the room's own look, the album artwork, or your image or video), and it is in the menu only where a background can be seen.
- **Strata**'s words are brighter before they are sung, and **Code** draws its small text without coloured edges.
- **Orbit, Runway and Refraction leave.** If you had one of these rooms selected, Halo opens Listening room. The Orbit halo light stays.

## In 0.11.0

- **Phone, a new lyric style.** Your song pops up on a phone a few words at a time: on a timer, a map, a payment, a card or a message. It is in **Lyrics**, after Cutout.
- **Strata, made again.** Solid letters stand in a canyon of layered card in your song's colours. A word rises as it is sung, and the camera flies on past the letters into the canyon with every line.
- **Afterimage, made again.** Words land white-hot, and their ghosts stay burned in: first glowing, then dark in the song's other colour. The last words stay through a break.
- **Departures** is sharp while it flips. The letters rushing past on a tile used to be smeared; each one is now drawn clearly, and the lines between the rows stay as smooth as in 0.10.2.

Strata and Afterimage are in **Modes**: choose **Add to my modes** or **Use mode**. If you already use one of them, it changes to the new look by itself.

## In 0.10.2

- The lines in **Departures** are smooth. The metal rails between the rows used to climb in small steps where they were out of focus, and break slightly from one flap to the next. Each rail is now one straight, even line.
- The row in focus melts into the blur beside it instead of stopping at the edge of a flap, falling flaps have a clean edge, and a line no longer flashes as it turns white.
- **Visual**, **Monument** and **Marquee** are no longer part of Halo. If you were using one of them, Halo switches to **Fisheye**; pick another in **Lyrics** at any time.

## In 0.10.1

- **Departures** has one even focus. It glides from word to word and everything grows softer smoothly away from it, so no blurred letter stands between sharp ones any more. The board no longer darkens all at once when the singing returns after a break.
- **Marker** lets go of a line slowly. The old line drifts out of focus over half a second while the next one is sharp by its first word, the light moves over with it, and the pen travels to the next row instead of jumping there.

## In 0.10.0

Four new lyric styles film your song as something real, with a moving camera, a cut for every line and your song's own colours. All four are in **Lyrics**, beside Code.

- **Marker.** Your song on a printed page, filmed up close while a highlighter runs over every word. It cuts between a book, a newspaper, a typed letter, a notebook and more.
- **Departures.** A station board that clatters into each line, flap by flap, as it is sung.
- **Opening titles.** The first minute of a film: wide lettering, light pouring through haze and a new shot for every line.
- **Cutout.** Stop-motion paper, with words cut from magazines and laid over torn pieces of your cover.

They look best full screen, in the rooms that show only words: **Lyrics only**, **Flow lyrics** and **Reflection wallpaper** in **Immersive**. They work as floating lyrics on your desktop too. Under **Reduce motion** the camera and the pictures hold still.

![Marker, Departures, Opening titles and Cutout](docs/images/halo-filmed-lyrics.png)

## In 0.9.0

- **Liquid is real water now.** One body of water runs round your screen: slow swells, drops that gather on the top edge, beads sliding down the sides and a pool rocking along the bottom. A beat lifts it and sends out ripples; it no longer races round the screen with **Momentum**.
- **Code, a new lyric style.** The song is typed live into a code editor as it is sung, so "I need you" becomes `i.need(you);`. Two people type in turn, and the camera follows the cursor, sways and whips back for every new line. **Code** is orange and white.
- **Code colour** is the same page in your song's colours: the words, the cursors, the tab and the page itself change with every song, and the light under the page swells with the music when **Music sync** or **Momentum** is on.
- **Reflection wallpaper, a new Immersive room.** Your cover fills the screen under slow, moving water. Switch your own **Background** on, and the water moves over your image or video instead. The words stay readable on any cover.

Choose Liquid in **Lighting**, Code and Code colour in **Lyrics**, and Reflection wallpaper in **Immersive** or its **Room ›** menu. Under **Reduce motion** all of them hold still, and Code shows each word whole.

![Liquid round a desktop, Reflection wallpaper over a painted cover, Code, and Code colour](docs/images/halo-water-and-code.png)

## In 0.8.4

- **An update dot.** When a new version has downloaded and been checked, a small red dot sits on the **Settings** key until you install it. The first time you open Settings after that, it goes straight to **Updates**, where **Update now** is. Halo still asks before installing, and the dot never shows while a download is under way.

## In 0.8.3

- **Flow lyrics, a new Immersive room.** Just the words, on Flow's river of colour from your cover: no album cover or credits, and the lyrics large across the middle as in **Lyrics only**. Your own background shows in it as it does in Flow. Choose it from Immersive's **Room ›** menu or in **Immersive** at the top of Halo.

## In 0.8.2

- **Cards that play your song.** In **Settings → Lyrics**, each style's card shows the line you're hearing, in that style, as the song plays. Through an intro or an instrumental break a card waits on the next line, so it never sits empty. In **Settings → Immersive**, each room's card shows your song's cover and title, its place in the song (Vinyl's tonearm, Horizon's sun) and the words being sung. With no song playing, or a song without synced lyrics, the cards show sample words as before.

## In 0.8.1

- **A shorter update card.** When a new version is ready, Halo shows the version, one line about it and **Update now**; the full notes are a click away on GitHub.
- **Update history.** Every version, newest first, with its date and one short line, and any waiting update on top. Open it from **Settings → General → Updates** or the tray menu.

## In 0.8.0

- **Three new Immersive rooms.** **Flow** pours your cover into a bright, slowly turning river of colour that fills the screen; dark covers glow in the song's own colours. **Vinyl** is a turntable up close with the record's sleeve beside it: your cover turns on the label, and the tonearm moves across the record as the song plays. **Horizon** sets a sun in your song's colours over still water, lower and lower as the song goes on. Choose them from Immersive's **Room ›** menu or in **Immersive** at the top of Halo.
- **The original rooms take the song's colours.** Listening room, Lyrics only and Cinema are lit by the cover's vivid colours instead of pale tints, with a light that drifts slowly and swells with the music when **Music sync** or **Momentum** is on.
- **Nothing but the song.** Immersive no longer shows small print: no timing note, no room name beside the wordmark, and no captions inside Gallery or Refraction. The title, artist and album stay.
- **Backgrounds.** Flow keeps your own background (image, video or cover) under its light. Vinyl and Horizon draw a whole scene, so the menu's **Background** switch is off in those two, and a background video rests while they show.
- **Fix.** Refraction's glass fades out instead of ending in a hard-edged rectangle.

![Halo's new Immersive rooms with original demo covers: Flow, Vinyl, Horizon, and Flow with a pale cover](docs/images/halo-immersive-rooms.png)

## In 0.7.0

- **Halo updates itself.** New versions download in the background, are checked against the release's SHA-256 checksums, and install when you choose **Update now**; a version that fails to start is rolled back. See [Download](#download-for-windows).
- **Five mini player styles.** **Case** (the lit case), **Notch** (a tall card with Halo's mark, the clock on a bright tab, the cover with three lines of lyrics, a seek bar and big keys; green, or the song's colour with **Song colour accent**), **Capsule** (a slim pill with a round cover ringed by progress), **Disc** (the cover as a record that turns while the song plays) and **Poster** (the cover edge to edge with the lyric lettered over it). Right-click the mini player to switch, press **Ctrl+Shift+M** inside it for the next style, or choose in the tray menu or **Settings → General → Mini player**. A new style takes the old one's corner of the screen.
- **Floating lyrics size.** **Lyrics → Position & size → Adjust…** has a **Size** slider from 50% to 200%; the words and their area grow or shrink together and stay on screen.
- **Quieter breaks.** Afterimage, Cascade, Starline, Neon and Impact used to show the lines either side of an instrumental break around an empty centre; now the words fade away for the break and the next line fades in when the singing returns. The other styles keep their own break looks.
- **When no lyrics are found**, the Listening wall, Immersive and the mini player say **Your music. A little more alive.**
- **Scrolling scrolls.** Sliders and dropdowns change with the mouse wheel only after you click them, so scrolling down Settings no longer changes whatever the pointer crosses.
- **Smoother menus.** In Immersive's menu and the mini player's menu, moving diagonally toward an open flyout keeps it open, even across other rows.
- **Fixes.** Leaving Immersive puts the window back exactly where it was (a window that wasn't maximised used to come back too high). The **Settings** key opens Settings from Lighting, Lyrics and Immersive too.

![Halo's five mini player styles: Case, Notch (green and in the song's colour), Capsule, Disc and Poster](docs/images/halo-mini-players.png)

## In 0.6.0

- **The Gallery wall.** The window is a wall: the cover hangs as a framed print under a spotlight tinted by the song, a museum label carries the title, artist and album, and the lyric is lettered on the wall with the word being sung in the song's colour. The spotlight breathes only while music plays. Navigation is one row of places (**Listening**, **Modes**, **Lighting**, **Lyrics**, **Immersive**, with **Ctrl+1–5**) and a **Settings** button. Playback sits on a dark handset on every page.
- **Dark mode.** **Settings → General → Appearance** offers **Match Windows** (the default), **Light** and **Dark**: the same wall after hours.
- **The wall runs to the window's top edge**, with only Windows' minimise, maximise and close keys on it.
- **Any player.** Halo follows whatever plays through Windows' media controls: Spotify, a browser tab or a music app. If two play at once, it stays on the one it shows; when that one pauses and another plays, it switches. Video titles from browser tabs are cleaned before the lyrics search, so "Artist - Song (Official Video)" looks up the song.
- **Mini player** (**Ctrl+Shift+M**): a small always-on-top case with the print, the song, the line being sung and a fine progress line. Only the play key shows at rest; hover or Tab in for previous and next, the times, and the keys back to Halo and to the tray. Click the print to bring Halo back. (0.7.0 adds four more styles.)
- **Lyric share cards** (**Ctrl+Shift+S**): a 1080×1350 picture of the line being sung, the print and the label, on a light or dark wall. **Copy** or **Save PNG…**. Made on your PC; nothing is uploaded.
- **Immersive menu.** One key at the top left of Immersive holds **Room ›**, **Lyric style ›**, **Lighting ›**, **Background ›**, Modes and **Return to Halo**. The room's player bar is the same handset as the main window, with Mini player and Return. **F11** goes in and back out.
- **Better word timing.** Without word timestamps, words are now placed at the song's own pace, so a line ends when the singing would rather than being stretched to the next line. On 39 hand-timed songs this cut the typical error from 272 ms to 189 ms. With **Learn word timing from playback** on, a new model that has heard real singing places words on replays: typical error 71 ms (was 128 ms), and two thirds of lines are learned on the first listen. See [Lyrics](#motion-and-lyric-styles).
- **Starline** now draws only the line: it travels to the next star and lands exactly as that word is sung, and the star sparks there. Its speed follows the song.

Already in 0.5.0 and 0.4.0: Momentum, vivid album colours, the Neon and Liquid halo lights, the GPU lens for Fisheye, Lucide symbols, Strata and the glow lyric styles (Cascade, Starline, Neon, Impact), and optional word timing from playback.

Earlier highlights: the Modes library with live previews, smoother audio pulses, missing-cover recovery, saved lyric corrections per song, Ship's whole-line lyrics, and custom immersive backgrounds.

![Halo Settings on the wall, with General selected and a live monitor preview](docs/images/halo-settings.png)

## Use the app

1. Open **Halo.exe** from the extracted **Halo** folder. If you built from source, it is in `dist/Halo/Halo.exe` (or `<dir>/Halo/Halo.exe` when built with `--dist-dir <dir>`).
2. Play a song. Halo detects it automatically through Windows' media controls; no login, API key or Premium account is required by Halo. **Settings → General → Music source** shows which player Halo is following.
3. The row at the top holds **Listening**, **Modes**, **Lighting**, **Lyrics** and **Immersive** (**Ctrl+1** to **Ctrl+5**). **Settings** (**Ctrl+,**) opens on **General**; **‹ Back to listening** or **Esc** leaves it. **Lighting**, **Lyrics** and **Immersive** each show a live monitor preview on the right. Changes save automatically, and the handset stays available on every page. **Lighting** contains the screen-edge and audio switches, style picker, light sliders and colour controls. **Album colours** lights the halo with the two most vivid colours in the cover, raising dark ones while keeping their hue, and fades between tracks; lyrics and accents use readable tints of the same colours. **General** has **Appearance**, **Reduce motion** and the optional **Find missing covers online** switch, which is off by default.
4. The handset holds previous, play, next and the timeline, then **Share** (**Ctrl+Shift+S**), **Mini player** (**Ctrl+Shift+M**) and **Immersive** (**F11**). **Space** plays and pauses; **Ctrl+Left** and **Ctrl+Right** skip. The mini player stays on top in the style you choose (Case, Notch, Capsule, Disc or Poster); drag it anywhere, click its cover or press **Esc** to bring Halo back, and right-click it to change its style.
5. In **Lyrics**, turn on **Floating lyrics**, then minimize Halo or close its window to the tray. Lyrics keep advancing above your desktop with clicks passing through them. Restoring the window, or opening the mini player, hides the floating text.
   Use **Adjust…** in the **Position & size** row to choose a monitor, drag the preview, adjust horizontal/vertical position, use the nine presets, or make the words larger or smaller with **Size** (50–200%). **Preview on desktop** shows the actual placement while the settings are open. **Reset position** restores bottom-center placement on the primary display.
6. **Immersive** (**F11**) opens the selected room inside the same window: Listening room, Lyrics only, Cinema, Flow, Flow lyrics, Poster wall, Cassette, Vinyl, Horizon, Deep space or Reflection wallpaper. The menu key at its top left changes the room, lyric style, lighting and background, and returns to Halo. The header and player fade, and the cursor hides, after 1.5 seconds without cursor movement; move the mouse to reveal them. Press **Space** to play/pause and **Esc** or **F11** to return.
7. Right-click Halo's icon in the system tray to open Halo, Settings, Modes, the mini player (and choose its style) or immersive view, toggle the screen-edge glow, **Check for updates**, see the **Update history**, or **Quit Halo** completely.

**Try the visual demo** on the Listening page previews lighting and original timed text without a player. **Back to your music** ends the demo. The demo does not play audio.

The main window opens centered in your monitor's usable area, and maximizing is remembered. Settings previews use the same glow and lyric renderers as the app, except that Fisheye in Settings and the Modes library is drawn with the standard painter. When synced lyrics are missing, the large preview shows clearly labelled original sample words without starting demo mode or changing playback. The style and room cards play the current song too, and fall back to the same sample words. Page changes, hover effects and switches animate gently; **Reduce motion** settles them immediately.

## Motion and lyric styles

- **Aura:** calm, balanced album-colour light.
- **Orbit:** two lights, one in each colour, circling the screen on a thin line. They sweep fast and large along the bottom, then slow and shrink over the top.
- **Wave:** moving colour ribbons around the screen.
- **Pulse:** breathing light in Flow; in Music sync, bass and percussion accents drive a strong inward bloom and brightness changes.
- **Prism:** a revolving spectrum based on the album palette.
- **Neon:** a glass tube floating just inside the screen edge, with a white-hot filament. Top and bottom glow in one colour, the sides in the other. The four tubes behave like tubelights that sometimes fail to start: a random group goes dark, flashes a few times and catches. With synced lyrics these starts land on lyric lines, and with **React to audio** the struggling tubes flash with the music's loud accents.
- **Liquid:** water held to the edges of the screen, with slow swells, hanging drops, beads sliding down the sides and a pool along the bottom. Your two colours drift through it like ink. Beats lift it and leave ripples, but never hurry it.
- **Equalizer:** stacks of light round the edge, one for each band of the sound, bass at the bottom and treble at the top. It shows the sound itself, so choosing it turns on **React to audio**.
- **Fireflies:** tiny lights that wander on their own, then gather and flash together on the beat.
- **Eclipse:** the sun's thin edge round the screen, with a soft corona and flares on loud moments.
- **Storm:** thunderclouds lit from inside by the beat, with a bolt on the biggest hits. It keeps its own colours.

The lyric-style selector controls the main preview, floating lyrics and the immersive scenes, except Vinyl, which has its own lettering on the wall:

- **Ship:** smooth whole-line scrolling, smaller surrounding lines and fine, unframed illustrations. No word highlighting or spotlight box.
- **Fisheye:** a kinetic word stack with quieter surrounding words and tilted colour strips, bent by a GPU lens when one is available, with [Lucide](https://lucide.dev) line symbols.
- **Code:** the song typed live into a code editor, letter by letter, in orange and white. A camera follows the cursor, sways and whips back for each new line.
- **Code colour:** the same editor in your song's own colours, with a light under the page that swells with the music.
- **Marker:** your song on a printed page, filmed up close while a highlighter runs over every word, cutting from one document to the next.
- **Departures:** a station board that clatters into each line, flap by flap, as it is sung.
- **Opening titles:** the first minute of a film, with wide lettering, light through haze and a new shot for every line.
- **Cutout:** stop-motion paper, with words cut from magazines and laid over torn pieces of your cover.
- **Phone:** your song pops up on a phone a few words at a time, as a timer, a map, a payment or a message.

Open **Modes** (or **Browse modes** in Immersive's menu, or **Modes** in the tray menu) to browse live previews of more lyric styles, immersive rooms and halo lights. **Add to my modes** saves a look to its usual selector; **Use mode** adds and applies it. Search, category filters, **My modes** and **Hide included** help keep your collection organised.

Nine additional designs are available in the bundled gallery:

| Lyrics | Halo light |
| --- | --- |
| **Afterimage** — words land white-hot and their ghosts stay burned in | **Aurora** — flowing light curtains |
| **Strata** — solid letters in a canyon of coloured card, with a camera that flies on into it at every line | **Echo** — opposing waves and expanding ripples |
| **Cascade** — words climb a rising stack, the newest large and lit on a bold block | **Meteor** — three separated comets and their trails |
| **Starline** — a bright line travels to each word and lands as it is sung, where the star sparks; each verse clears for the next | |
| **Neon** — a line of glass tubes that strike on word by word | |
| **Impact** — one huge word at a time, thrown at the screen with a shockwave | |

Previews follow the current song's lyrics, playback position, saved correction and artwork. Clearly labelled sample words appear when timed lyrics are unavailable. Preview motion can be paused and honours Reduce motion. See the [Modes guide](docs/modes.md).

**Word timing.** Ship follows the source's line timestamps. The word-based styles use supplied word timestamps from LRCLIB, Unison, lrc.red or an Enhanced LRC import when available. Otherwise they estimate when each word is sung: each line is sung at the song's own pace, taken from its fullest lines, with words weighted by their syllables and the last word held. The lyrics badge distinguishes **Word synced**, **Mixed timing**, and **Line synced · words estimated**. Supplied timestamps can still be inaccurate.

**Learn word timing from playback**, off by default, listens to your PC's sound while a song plays. On a first listen the words keep the estimate while Halo listens (the badge reads **Line synced · learning word timing**). When the song ends, the lines it heard clearly are saved, and replays use them (**Word timing learned on this PC**); lines it was unsure of stay estimated until another listen. Learned timing is an estimate, not verified sync.

Measured on 39 hand-timed songs in English, French, German and Spanish that were never used for training or tuning, with line starts made a little inexact as real lyrics are:

| | Typical error | Words within 0.1 s |
| --- | --- | --- |
| Estimate (learning off, or a first listen), 0.5.0 | 272 ms | 23% |
| Estimate, 0.6.0 | 189 ms | 30% |
| Replay with learned timing, 0.5.0 | 128 ms | 45% |
| Replay with learned timing, 0.6.0 | 71 ms | 58% |

Click a visible lyric to seek to that line. **Reduce motion** keeps steady typography and a calm halo, and pausing freezes the animated flow.

In **Lyrics** → **Timing & lyrics**, **Earlier** advances lyrics by 0.1 seconds and **Later** delays them. The slider supports a correction of up to 10 seconds either way. **Reset** clears this recording's correction. Corrections are remembered across song changes and restarts. A fixed correction cannot repair uneven timestamps.

For different or incorrect words, use **Wrong lyrics? Choose a match…** to compare matched releases, their album, duration and a short preview. Your chosen source is remembered. You can also **Import timed lyrics…** from UTF-8 `.lrc`, Enhanced LRC (`.lrc` or `.elrc`), or Lyricsfile 1.0 (`.lyricsfile.yaml`, `.yaml`, `.yml`). Saved choices and imports take priority over automatic lookup. **Use automatic lyrics again** clears the saved source while keeping its timing correction.

## Immersive backgrounds

Open **Immersive** at the top, or **Background › Background settings…** in Immersive's menu. Select the **Room's own** look, current-song **Album artwork**, a local **Image**, or a local **Video**. The menu's **Background ›** list switches between the room's own look, the album artwork and the image or video you chose last. These choices apply inside Halo's immersive view; they do not change the Windows desktop wallpaper. Flow and Flow lyrics show your background in place of their own colour field, and Reflection wallpaper lays its water over it in place of the cover. Poster wall, Vinyl, Horizon and Deep space draw a whole scene, and the lyric styles that fill the screen cover everything in Lyrics only and Cinema (all but Code in Flow lyrics and Reflection wallpaper too), so your background isn't shown there and **Background ›** leaves the menu until it can be seen again.

The right-hand preview uses the actual media and rendering controls. Start with **Cinematic**, **Soft focus**, **Vivid**, **Monochrome** or **Dreamy**, then adjust blur, dimming, saturation, vignette and album-colour tint. Framing controls include fill/fit, zoom and horizontal/vertical focus. Still, drift and breathe motion have an adjustable speed.

Videos loop silently. Playback can follow music or continue while the immersive view is open. Hidden views stop decoding, and Reduce motion freezes moving backgrounds. Supported video formats depend on the available decoder; an unreadable or missing file falls back to the room's own look and shows a useful status in settings. Media files stay in their original location, so keep them available after selecting them.

Album backgrounds use your player's artwork by default (**Player cover**). Selecting **Online** searches MusicBrainz and Cover Art Archive for the current recording, while keeping the player's foreground cover. The player's artwork is used while a matching online image is unavailable.

The halo preserves dark, saturated and neutral colours. Black creates an unlit section instead of a grey or opaque black border. Rim thickness is independent of the soft glow's spread and opacity. Changing either colour switches to **Custom**; preset changes preserve your saved custom colours and brightness values.

**Flow** moves at a steady speed, **Music sync** swells on output-audio accents, **Momentum** lets each beat push the colours around the screen before they coast, **Idle** moves slowly and **Still** keeps the light stationary. The audio toggle stays in sync with Music sync and Momentum. Music sync adapts to the playback volume and detects sudden bass and percussion changes; it does not estimate tempo or predict a precise beat grid.

Lighting research used [Lumn's official overview](https://www.trylumn.xyz/). Lyric styling was guided by the Verci demo video supplied with this project. Halo uses its own native renderer, motion and layouts. Its line symbols are [Lucide](https://lucide.dev) icons, matched to words by Halo's own word list.

## What this version does

- Reads title, artist, album artwork, playing/paused status, duration and timing from Windows' media session for the player it follows: Spotify, a browser tab or a music app.
- Provides previous, next, play/pause and timeline seeking controls for that player.
- Shows animated line-synced lyrics and uses supplied word timestamps where available, with an estimated fallback at the song's pace.
- Searches other releases and common title spellings. Every lookup route checks title, artist, duration and explicit performance/version labels; matching albums and closer durations rank first. When a library lists a song's artists or film differently, it still matches if the length agrees within two seconds. For a browser tab only, if nothing matches, it searches again without trusting the reported length, still requiring the same title, artist and version. This conservative matching can leave some songs without lyrics.
- Saves a timing correction from −10000 to +10000 ms for each recording.
- Remembers imported timed lyrics and deliberately selected sources by title, artist, album and rounded duration.
- Optional **React to audio** analyses local output levels and bass/percussion changes via WASAPI loopback. Otherwise, the glow moves gently.
- Saves preferences and minimizes to the tray when its main window is closed.

## Privacy and limitations

Song details and artwork are read locally through [Windows media controls](https://learn.microsoft.com/en-us/uwp/api/windows.media.control.globalsystemmediatransportcontrolssessionmanager). Lyrics requests send the current song title, artist, album and duration to [LRCLIB](https://lrclib.net/docs). At the same time its title, lead artist and duration go to [Unison](https://docs.betterlyrics.org/unison), a library of lyrics synced by its community, and its title and lead artist to [lrc.red](https://lrc.red/api) (formerly BiniLyrics). No account or credentials are requested. Automatic results are cached in memory. Explicitly chosen or imported lyrics and song corrections are saved locally in `saved-lyrics/` beside Halo's settings. Saved records are bounded to 2 MiB each and 512 recordings. Share cards are made on your PC and saved or copied only where you choose.

**Players.** Halo follows players that report to Windows' media controls, the ones shown in Windows' media flyout. Players that don't report cannot be named, though the halo still reacts to their sound. Halo was tried with the Spotify app and with Apple Music in Brave; other browsers and apps are expected to work the same way but were not tried. A muted video playing in another tab can take over a second and a half after your player pauses. An upload titled "Song - Artist" (the reverse of the usual order) is read backwards and finds no lyrics.

Players sometimes omit their cover from Windows' media feed. Halo retries late or failed artwork and refreshes the cover and album colours when it arrives. If you enable **Find missing covers online**, Halo sends song-title/artist search terms to [MusicBrainz](https://musicbrainz.org/doc/MusicBrainz_API) and requests the matching release's front cover from [Cover Art Archive](https://musicbrainz.org/doc/Cover_Art_Archive/API). The player's artwork takes priority. No login details or audio are sent for cover lookup.

**Updates.** Unless you turn off **Check for updates automatically**, Halo asks GitHub's API for the latest release of this project when it starts and every six hours (or, when GitHub is limiting requests, its release page), and downloads the new version from GitHub's release downloads. These requests carry only a generic app name ("Halo-Updater"): no song, account, settings or PC details. GitHub sees your IP address, as any website does. A download is installed only if its SHA-256 matches the release's `SHA256SUMS.txt`. Downloads wait in `updates` beside Halo's settings until installed or replaced.

Audio-reactive mode measures **all sound on the current default output device**, including other apps. It does not use the microphone, save recordings or send audio anywhere. If the output device changes, it reconnects. Silence and incompatible devices fall back to gentle motion.

**Learn word timing from playback** is optional and off by default, in **Lyrics → Timing & lyrics**. While it is on and a song is playing, a small model running on this PC analyses **all sound on the current default output device**, including other apps, to place each lyric word. Audio stays in memory for about 30 seconds at most and is never saved or sent anywhere; only word times are stored, in a `learned-timing` folder beside your settings, for up to 512 songs. **Forget learned timing** and **Forget all** remove them. It cannot follow lyrics in scripts other than Latin, or imported lyrics; those keep the estimate. Spotify's User Guidelines restrict recording content and feeding it into machine learning models, so turn this on only if you accept that.

Lyrics coverage and accuracy depend on LRCLIB, Unison, lrc.red or your import. All three are asked at once, and what is shown stays for the whole song. Lyrics LRCLIB has timed by line give way to word-timed ones from Unison or lrc.red only when both have the same words at the same moments. Lyrics from Unison (with the person who submitted them) and lrc.red name their source, beside the lyrics and as their last line. When words are wrong, choose a different matched source or import corrected timed lyrics. A constant offset helps consistently early/late lyrics; it cannot repair uneven drift. If the service is unavailable, use **Retry** after a moment. Ads, podcasts, videos and untimed tracks may have no synced lyrics. Unless **Learn word timing from playback** is on, Halo does not analyse the vocals.

Malformed or unusually large lyric inputs are rejected before display. Imports are limited to 512 KiB, 2,000 cues, 32 timestamps per source line, 2,000 characters and 256 words per cue, and 20,000 expanded words and 250,000 expanded characters across the track. HTTP lyric responses are limited to 4 MiB. A rejected import keeps the current lyrics.

This app uses an ordinary fullscreen view. It does not draw over the secure Windows lock screen. Overlays can also be hidden by games running in exclusive fullscreen.

Fisheye's lens, the Neon, Liquid, Equalizer, Eclipse and Storm halo lights, and the Reflection wallpaper and Deep space rooms run on the GPU through an offscreen OpenGL 3.3 context. If it cannot start or a pass fails, Halo falls back to standard drawing. `HALO_DISABLE_LENS=1` and `HALO_DISABLE_FIELD_GPU=1` force the fallbacks. These have been tested on one PC only. On laptops with two GPUs, Windows may run them on the discrete GPU; choose **Power saving** for `Halo.exe` in Windows graphics settings to avoid that.

The portable build is unsigned. Source is included here so the app can be reviewed and rebuilt. Target: Windows 10 version 1809 or later, Windows 11, x64. Only the current development PC has been tested so far.

## Troubleshooting

- **Downloaded “Source code (zip)” or used Code → Download ZIP?** That is the developer source. Use the **Download Halo for Windows** link at the top of this page to get the ready-to-run app.
- **Missing files or the app does not start?** Extract the entire ZIP first. Keep the `_internal` folder beside **Halo.exe**; copying only the executable will not work.
- **Windows shows a publisher or SmartScreen warning?** This build is unsigned. Check that your download came from this repository's Releases page. A SHA-256 checksum is included with each release.
- **No song appears?** Start playback, and check that the song shows in Windows' media flyout (the panel that appears when you press a volume key). Halo can only follow players that appear there.
- **Halo shows the wrong player?** It stays on the player it is showing while that one plays. Pause it, and Halo switches to the one still playing.
- **No lyrics?** Some tracks have no timed lyrics. Try **Retry** or import a local `.lrc` file in **Lyrics**.
- **Closed the window but Halo is still running?** It stays in the system tray. Right-click its icon → **Quit Halo** to stop it completely.

## Run from source

Python 3.12 is used for this build. From this folder:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe main.py
```

All app code is in `halo/`.

Source runs keep settings/logs in `.data/` beside the source. Packaged builds use `%LOCALAPPDATA%\Halo`. `HALO_DATA_DIR` overrides that location. Logs rotate and record status and errors; Halo does not intentionally record audio samples or lyric text. Learned word timing files hold word times, a hashed recording key and the lyric source id. The source id and file dates amount to a listening history, so treat that folder as private. Developer diagnostics and explicitly requested screenshots/reports can preserve listening metadata or visible lyrics, so review those files before sharing them.

## Build and verify

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\python.exe qa_check.py
.venv\Scripts\python.exe diagnostics.py
.venv\Scripts\python.exe build.py
```

`diagnostics.py` only reads the media session; it does not change playback. `qa_check.py` checks UI state, overlays and worker shutdown using original demo text. The test suite covers timestamp parsing, matching, player choice, pause/resume/seek, audio levels, motion controls, rendered halo modes and lyric typography.

Install `requirements-dev.txt` for the packaging tool (PyInstaller). `build.py` runs PyInstaller with command-line options; it does not use a `.spec` file. It uses a clean native-library search path and includes an icon, dependency notices, this guide, the `docs` folder and a portable ZIP. Run the build in a normal Windows development environment; restricted application containers cannot access the desktop media session.

By default, `build.py` writes the app folder to `dist\Halo`, the archive to `dist\Halo-Windows-x64.zip` and its checksum to `dist\SHA256SUMS.txt`. With `--dist-dir <dir>`, it writes them under `<dir>` instead. Publish `SHA256SUMS.txt` with the ZIP: the updater installs a download only if it matches. The package contains `source-manifest.json`, which records the exact module hashes, and `VERSION.txt`, which records the version from `halo/__init__.py`.

If Halo may be running from an existing build, do not overwrite that folder. Package with `--dist-dir` pointing to a fresh, empty staging folder, check the new executable, quit the running Halo from its tray icon, then replace the existing app folder.

The packaged app must be distributed as **the whole `Halo` folder** (or the ZIP that contains it), including `_internal` and `licenses`. Keep the bundled dependency licenses and notices with it.

## Dependencies and data

Qt for Python / PySide6 (LGPLv3), PyWinRT (MIT), NumPy (BSD), SoundCard (BSD), PyYAML (MIT; reads imported Lyricsfile documents), Lucide (ISC, with MIT for its Feather-derived icons; Halo's line symbols). PyInstaller is the build tool. Their bundled licenses and notices are retained in the portable distribution. This project includes no Spotify assets, credentials or copyrighted lyric fixtures.

**The word-timing model** (`halo/word_model_weights.py`, used only when **Learn word timing from playback** is on) was trained by this project on LibriSpeech (CC BY 4.0), Slakh (CC BY 4.0) and the Groove MIDI Dataset (CC BY 4.0), then fine-tuned on sung sections from [MUSDB18](https://sigsep.github.io/datasets/musdb.html) with the [MUSDB18 lyrics extension](https://zenodo.org/record/3989267) by Kilian Schulze-Forster, Clément Doire, Gaël Richard and Roland Badeau. MUSDB18 is provided for educational, non-commercial use, and the lyrics extension is licensed under CC BY-NC-SA 4.0. The weights hold no audio or lyrics. Halo is free and non-commercial; see `licenses/word-model/NOTICE.md` in the download.
