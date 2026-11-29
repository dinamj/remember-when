# Ceremony sounds

Played by the award ceremony (`frontend/src/player/sfx.ts`), through the same audio output as the narrator's voice. About 9 dB quieter than the voice clips (these about -28 LUFS, the Gradium clips about -19.5).

| File | What | When |
|---|---|---|
| `buildup.mp3` | soft rising pizzicato run (1.3 s) | after an award's tease, before the winner |
| `reveal.mp3` | short pizzicato flourish and soft applause (3.2 s) | the winner's name |
| `buildup-star.mp3` | rising steel-drum run (1.7 s) | "And the star of the day is…" |
| `reveal-star.mp3` | steel-drum flourish and longer applause (5.2 s) | the star of the day's pedestal |

## Sources and licence

All CC0 (public domain, no credit required; credited here anyway):
- Jingles: "85 short music jingles" by Kenney (kenney.nl), CC0, https://opengameart.org/content/85-short-music-jingles. Used: `jingles_PIZZA02`, `jingles_PIZZA10`, `jingles_STEEL02`, `jingles_STEEL10`.
- Applause: "Applause in a large hall or church", CC0, https://opengameart.org/content/applause-in-a-large-hall-or-church (`applause-clapping-church-crowd-immersive.wav`).

## How they were made (Nov 28)

ffmpeg, mono 44.1 kHz MP3 at 80 kbit/s (MP3 so every browser decodes it, iOS Safari too). `J`: the jingle pack's `OGG` folder, `A`: the applause wav.

```bash
enc=(-ac 1 -ar 44100 -c:a libmp3lame -b:a 80k)
ffmpeg -i $J/jingles_PIZZA/jingles_PIZZA02.ogg -af "volume=-15dB,apad=pad_dur=0.3" "${enc[@]}" buildup.mp3
ffmpeg -i $J/jingles_STEEL/jingles_STEEL02.ogg -af "volume=-16dB,apad=pad_dur=0.3" "${enc[@]}" buildup-star.mp3
ffmpeg -i $J/jingles_PIZZA/jingles_PIZZA10.ogg -ss 5 -t 3 -i $A -filter_complex "[0:a]aformat=channel_layouts=mono,volume=-15dB[j];[1:a]aformat=channel_layouts=mono,volume=-7dB,afade=t=in:d=0.35,afade=t=out:st=1.4:d=1.6,adelay=150[c];[j][c]amix=inputs=2:duration=longest:normalize=0" "${enc[@]}" reveal.mp3
ffmpeg -i $J/jingles_STEEL/jingles_STEEL10.ogg -ss 20 -t 5 -i $A -filter_complex "[0:a]aformat=channel_layouts=mono,volume=-15dB[j];[1:a]aformat=channel_layouts=mono,volume=-6dB,afade=t=in:d=0.5,afade=t=out:st=2.6:d=2.4,adelay=200[c];[j][c]amix=inputs=2:duration=longest:normalize=0" "${enc[@]}" reveal-star.mp3
```
