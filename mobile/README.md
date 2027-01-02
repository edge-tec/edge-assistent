# Edge Voice

Use the Android APK on Android 9+ or open ios/EdgeVoice.xcodeproj with Xcode, select a signing team and a physical iPhone running iOS 16+, and run EdgeVoice. The Android test build uses the local Android debug key. Rebuild with bash mobile/android/build-local.sh using JDK 21, Android SDK 35, Build Tools 36.0.0 and the Gradle cache versions listed in that script.

Start a call while the app is visible. Sign in with the existing assistant password and optional 2FA code for https://assistent.edgetec.org. Grant microphone permission. Allow Android notifications to keep Stop and Mute accessible. The app sends audio to the existing assistant service during an active call, including while locked. Gemini Live streams 16 kHz mono PCM. Hands-Free sends WAV turns after a pause. No boot listener or automatic cold start is installed.

If the server requests a speaker challenge, repeat the spoken digits. PIN-only mode requires the existing web verification flow. When the service switches away from Live it may request a new utterance. Use Stop to end the session. An interruption such as a phone call, a terminated app, expired authentication or a network outage may require restarting the call.

## Physical device checks

1. Ask for the time with the screen on in Hands-Free. Lock for two minutes, ask a different question and listen for the reply. Repeat in Gemini Live.
2. Test a wired or Bluetooth headset and the speaker separately. Verify that Mute suppresses input while locked and stays muted through a network change.
3. Use Stop, check the microphone indicator clears, then unlock. The app must not start another call on its own.
4. Verify a failed login, microphone permission denial and an incoming phone call stop capture. Do not use public posting or other actions as test prompts.
