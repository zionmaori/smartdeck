# SmartDeck: getting started

SmartDeck turns a 10.1" touch panel into a set of buttons for your PC: open apps, mute the mic, control music and more.
If you use Home Assistant, it can also control your home, and Hezi, the desk buddy, can take voice commands.

This is an early version. If a step doesn't work, note what the setup page says and [report it here](https://github.com/zionmaori/smartdeck/issues).

## What you need

- A **Guition JC8012P4A1** panel (10.1"). Other panels won't work.
- A PC with Windows 10 or 11.
- A USB cable that carries data. Many cables only charge.
- A 5 V, 2 A (or stronger) USB wall adapter for the panel.
- 2.4 GHz Wi-Fi. The panel can't use 5 GHz. The PC and the panel must be on the same home network.

## Set it up

1. **Install it on the PC.** Download [SmartDeckSetup.exe](https://github.com/zionmaori/smartdeck/raw/main/package/out/SmartDeckSetup.exe), run it and press **Install**. Windows may warn about an unknown publisher: choose
   **More info**, then **Run anyway**, but only if you downloaded it from this page. If Windows asks about network access
   for Python, allow it on **private networks**.
2. **Install it on the panel.** Connect the panel to the PC with the USB cable. On the page that opened, choose the USB port and the
   batch number from the sticker on the panel, then press **Install**. It takes a few minutes. This replaces everything on the panel.
3. **Connect the panel to Wi-Fi.** Move the panel to the wall adapter. Pick your network on the panel and type the password there.
4. **Choose features.** Back on the PC, open **Features** and turn on what you want.

The panel and your PC are paired during step 2, so there is no code to type.

## Change the buttons

Open **SmartDeck Editor** from the Start menu. Click a button to change it, or drag it to move it. Then press **Save to panel**.
The panel updates in a few seconds.

## Features (all optional, off at first)

| Feature | What it does | What it needs |
|---|---|---|
| Home Assistant | Up to 12 lights, switches, locks and other devices on the panel | Its address and an access token |
| Hezi | A friendly face on the panel that can also speak | Nothing. To hear him, choose a speaker on your PC |
| Voice commands | Tap Hezi's face and say what you want | Home Assistant and Hezi switched on, a microphone on the PC, and a voice assistant with speech-to-text in Home Assistant |

To get an access token, open your profile in Home Assistant, then **Security**, and create a **long-lived access token**.

A tap locks a lock. Opening it needs a long press.

## If something doesn't work

| Problem | Try this |
|---|---|
| The panel isn't in the USB list | Use another cable, or the panel's other USB socket |
| The panel doesn't answer while installing | Hold **BOOT**, press **RST** once, let go of **BOOT**, and try again |
| Stripes on the screen | Install again with the other batch number |
| The panel keeps restarting | Use a stronger wall adapter, not the PC's USB port |
| The panel lists no networks | Press **Update Wi-Fi chip** on the panel and wait a minute |
| The panel is on Wi-Fi but doesn't find the PC | Allow Python on private networks in Windows Firewall. Don't use a guest network |
| Buttons do nothing | The PC must be on, and you must be signed in to Windows |

## Good to know

- Buttons and home devices work only while the PC is on.
- The panel keeps your Wi-Fi password. Your Home Assistant token stays on the PC.
- If you choose one of Hezi's natural voices, the text he says is sent to Microsoft to be spoken.
- To update, run the newer `SmartDeckSetup.exe`. Your buttons and settings stay.
- To remove it, open Windows **Settings**, then **Apps**, and uninstall SmartDeck. This also deletes your buttons and settings.
- The panel firmware includes open-source software (GPL). Its source code is in [this repository](https://github.com/zionmaori/smartdeck).
