import SwiftUI
import AVFoundation

@main
struct EdgeVoice: App {
    @StateObject private var call = VoiceCall()
    @State private var password = ""
    @State private var code = ""
    @State private var live = true
    var body: some Scene {
        WindowGroup {
            NavigationStack {
                Form {
                    Section("assistent.edgetec.org") {
                        SecureField("Assistant password", text: $password).textContentType(.password)
                        SecureField("2FA code if enabled", text: $code).keyboardType(.numberPad)
                        Picker("Mode", selection: $live) {
                            Text("Gemini Live").tag(true)
                            Text("Hands-Free বাংলা").tag(false)
                        }
                    }.disabled(call.active)
                    Section {
                        Label(call.status, systemImage: call.muted ? "mic.slash" : "waveform")
                        if call.active {
                            Button(call.muted ? "Unmute" : "Mute") { call.toggle() }
                            Button("Stop", role:.destructive) { call.stop() }
                        } else {
                            Button("Start call") {
                                call.start(password, code, live)
                                password = ""; code = ""
                            }.disabled(password.isEmpty)
                        }
                    } footer: {
                        Text("কল চলাকালে স্ক্রিন লকেও মাইকের অডিও সার্ভারে যাবে। বন্ধ করতে Stop চাপুন।")
                    }
                }.navigationTitle("Edge Voice")
            }
        }
    }
}

@MainActor final class VoiceCall: NSObject, ObservableObject {
    @Published var active = false
    @Published var muted = false
    @Published var status = "কল শুরু করুন"
    private let base = "https://assistent.edgetec.org"
    private var session = UUID()
    private var engine = AVAudioEngine()
    private var speaker = AVAudioPlayerNode()
    private let output = AVAudioFormat(standardFormatWithSampleRate:24000, channels:1)!
    private var stream: URLSessionWebSocketTask?
    private var work: Task<Void,Never>?
    private var playback: AVAudioPlayer?
    private var key = ""
    private var ready = false, hands = false, busy = false
    private let tts = AVSpeechSynthesizer()
    private var challenge: (audio:Data, expires:Date)?
    private var installed = false
    private var speech = Data()
    private var quiet = 0, loud = 0, backlog = 0
    private var generation = 0
    private var pending: Task<Void,Never>?
    private let net = URLSession(configuration:.ephemeral)

    override init() {
        super.init()
        NotificationCenter.default.addObserver(self, selector:#selector(interrupted),
            name:AVAudioSession.interruptionNotification, object:nil)
    }
    @objc private func interrupted(_ note: Notification) {
        if active, (note.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt) == AVAudioSession.InterruptionType.began.rawValue {
            stop("Audio interrupted · start again")
        }
    }
    func toggle() {
        muted.toggle(); challenge = nil
        generation += 1
        resetSpeech()
        status = muted ? "Mic muted" : "Listening"
    }
    func stop(_ message:String = "Call ended") {
        active = false; session = UUID(); generation += 1
        work?.cancel(); work = nil; pending?.cancel(); pending = nil
        stream?.cancel(with:.normalClosure, reason:nil); stream = nil
        playback?.stop(); playback = nil
        tts.stopSpeaking(at:.immediate); challenge = nil
        if installed {
            engine.inputNode.removeTap(onBus:0)
            speaker.stop(); engine.stop(); installed = false
        }
         engine = AVAudioEngine(); speaker = AVAudioPlayerNode()
        try? AVAudioSession.sharedInstance().setActive(false, options:.notifyOthersOnDeactivation)
        key = ""; ready = false; busy = false; muted = false; hands = false
        backlog = 0; resetSpeech(); status = message
    }
    func start(_ password:String, _ code:String, _ live:Bool) {
        guard !active else { return }
        active = true; status = "Connecting…"
        let id = session
        work = Task {
            do {
                let audio = AVAudioSession.sharedInstance()
                let granted = await withCheckedContinuation { c in
                    audio.requestRecordPermission { c.resume(returning:$0) }
                }
                guard id == session else { return }
                guard granted else { stop("Allow microphone access"); return }
                var req = URLRequest(url:URL(string:base+"/auth/login")!)
                req.httpMethod = "POST"
                req.setValue("application/json", forHTTPHeaderField:"Content-Type")
                req.httpBody = try JSONSerialization.data(withJSONObject:["password":password,"code":code])
                let (data,res) = try await net.data(for:req)
                guard id == session else { return }
                guard (res as? HTTPURLResponse)?.statusCode == 200,
                      let obj = try JSONSerialization.jsonObject(with:data) as? [String:Any],
                      let token = obj["access_token"] as? String else { stop("Check password and code"); return }
                key = token
                try configure(id)
                if live { await connect(id) }
                else { hands = true; status = "Listening · Hands-Free" }
            } catch { if id == session { stop("Check audio and network") } }
        }
    }
    private func configure(_ id:UUID) throws {
        let audio = AVAudioSession.sharedInstance()
        try audio.setCategory(.playAndRecord, mode:.voiceChat, options:[.defaultToSpeaker,.allowBluetooth])
        try audio.setActive(true)
        let mic = engine.inputNode
        try mic.setVoiceProcessingEnabled(true)
        engine.attach(speaker)
        engine.connect(speaker, to:engine.mainMixerNode, format:output)
        let src = mic.outputFormat(forBus:0)
        guard src.sampleRate > 0,
              let pcm = AVAudioFormat(commonFormat:.pcmFormatInt16, sampleRate:16000, channels:1, interleaved:false),
              let converter = AVAudioConverter(from:src,to:pcm) else { throw URLError(.cannotDecodeRawData) }
        mic.installTap(onBus:0,bufferSize:2048,format:src) { [weak self] buffer,_ in
            let cap = AVAudioFrameCount(ceil(Double(buffer.frameLength)*16000/src.sampleRate)+128)
            guard let out = AVAudioPCMBuffer(pcmFormat:pcm,frameCapacity:cap) else { return }
            var used = false
            let result = converter.convert(to:out,error:nil) { _,state in
                if used { state.pointee = .noDataNow; return nil }
                used = true; state.pointee = .haveData; return buffer
            }
            guard result != .error, let ptr = out.int16ChannelData?[0], out.frameLength > 0 else { return }
            let bytes = Data(bytes:ptr,count:Int(out.frameLength)*2)
            Task { @MainActor in
                guard let self = self, self.session == id else { return }
                self.capture(bytes)
            }
        }
        installed = true
        try engine.start()
        speaker.play()
    }
    private func connect(_ id:UUID) async {
        var errors = 0
        while session == id && errors < 6 {
            var req = URLRequest(url:URL(string:"wss://assistent.edgetec.org/voice/live/ws?voice=gemini%3AFola")!)
            req.setValue("Bearer "+key,forHTTPHeaderField:"Authorization")
            let ws = net.webSocketTask(with:req)
            stream = ws; ws.resume()
            let ping = Task {
                while !Task.isCancelled {
                    do { try await Task.sleep(nanoseconds:15_000_000_000); ws.sendPing { err in if err != nil { ws.cancel(with:.goingAway, reason:nil) } } }
                    catch { ws.cancel(with:.goingAway, reason:nil); return }
                }
            }
            let began = Date()
            do {
                loop: while session == id {
                    let event = try await ws.receive()
                    guard stream === ws else { ping.cancel(); return }
                    switch event {
                    case .data(let data): playPCM(data)
                    case .string(let str):
                        let obj = try JSONSerialization.jsonObject(with:Data(str.utf8)) as? [String:Any]
                        switch obj?["type"] as? String {
                        case "ready": ready = true; status = muted ? "Mic muted" : "Gemini Live"
                        case "interrupted": speaker.stop(); speaker.play()
                        case "switch_to_handsfree","speaker_guard":
                            hands = true; status = "Hands-Free"; break loop
                        case "reconnect_required","error": break loop
                        default: break
                        }
                    @unknown default: break
                    }
                }
            } catch {}
            ping.cancel(); ws.cancel(with:.normalClosure,reason:nil)
            guard session == id else { return }
            stream = nil; ready = false; backlog = 0
            if hands { return }
            errors = Date().timeIntervalSince(began)>60 ? 1 : errors+1
            status = "Reconnecting…"
            try? await Task.sleep(nanoseconds:UInt64(errors)*1_000_000_000)
        }
        if session == id { stop("Connection lost · start again") }
    }
    private func playPCM(_ bytes:Data) {
        let count = AVAudioFrameCount(bytes.count/2)
        guard count > 0, let buf = AVAudioPCMBuffer(pcmFormat:output,frameCapacity:count),
              let target = buf.floatChannelData?[0] else { return }
        buf.frameLength = count
        bytes.withUnsafeBytes { raw in
            for i in 0..<Int(count) {
                target[i] = Float(raw.loadUnaligned(fromByteOffset:i*2,as:Int16.self))/32768
            }
        }
        speaker.scheduleBuffer(buf)
    }
    private func resetSpeech() { speech.removeAll(); loud = 0; quiet = 0 }
    private func capture(_ bytes:Data) {
        guard active && !busy else { return }
        if !hands {
            guard ready, let ws = stream, backlog < 40 else { return }
            backlog += 1
            ws.send(.data(muted ? Data(count:bytes.count) : bytes)) { [weak self] error in
                Task { @MainActor in
                    guard let self = self, self.stream === ws else { return }
                    self.backlog -= 1
                    if error != nil { ws.cancel(with:.goingAway,reason:nil) }
                }
            }
            return
        }
        guard !muted else { return }
        let energy = bytes.withUnsafeBytes { raw in
            raw.bindMemory(to:Int16.self).reduce(0.0) { $0 + Double($1)*Double($1) }
        }
        if energy > 420*420*Double(bytes.count/2) { loud += bytes.count; quiet = 0 }
        else { quiet += bytes.count }
        guard loud > 0 else { return }
        speech.append(bytes)
        guard quiet >= 24000 || speech.count >= 800000 else { return }
        defer { resetSpeech() }
        guard loud >= 6400 else { return }
        let data = speech, id = session, turn = generation
        busy = true; status = "Answering…"
        pending = Task {
            defer { if id == session { busy = false; if !muted { status = "Listening · Hands-Free" } } }
            guard id == session, turn == generation else { return }
            do { try await answer(data,id) }
            catch { if id == session { stop("Request failed · check connection and owner verification") } }
        }
    }
    private func answer(_ pcm:Data,_ id:UUID) async throws {
        let boundary = UUID().uuidString
        var body = Data()
        func put(_ text:String) { body.append(Data(text.utf8)) }
        func number(_ n:Int,_ size:Int) {
            for i in 0..<size { body.append(UInt8(truncatingIfNeeded:n >> (8*i))) }
        }
        put("--\(boundary)\r\nContent-Disposition: form-data; name=\"session_id\"\r\n\r\n\(id.uuidString)\r\n")
        put("--\(boundary)\r\nContent-Disposition: form-data; name=\"audio\"; filename=\"voice.wav\"\r\nContent-Type: audio/wav\r\n\r\n")
        let original = challenge
        let turn = generation
        challenge = nil
        if let original, original.expires < Date() { throw URLError(.timedOut) }
        func wave(_ chunk:Data) {
            put("RIFF"); number(36+chunk.count,4); put("WAVEfmt "); number(16,4)
            number(1,2); number(1,2); number(16000,4); number(32000,4); number(2,2); number(16,2)
            put("data"); number(chunk.count,4); body.append(chunk)
        }
        wave(original?.audio ?? pcm)
        if original != nil {
            put("\r\n--\(boundary)\r\nContent-Disposition: form-data; name=\"proof\"; filename=\"proof.wav\"\r\nContent-Type: audio/wav\r\n\r\n")
            wave(pcm)
        }
        put("\r\n--\(boundary)--\r\n")
        var req = URLRequest(url:URL(string:base+"/voice/chat_audio_stream")!)
        req.httpMethod = "POST"; req.httpBody = body
        req.setValue("Bearer "+key,forHTTPHeaderField:"Authorization")
        req.setValue("multipart/form-data; boundary="+boundary,forHTTPHeaderField:"Content-Type")
        let (lines,res) = try await net.bytes(for:req)
        guard session == id else { return }
        if (res as? HTTPURLResponse)?.statusCode == 428 && original == nil {
            for try await line in lines.lines {
                guard session == id, turn == generation else { return }
                guard let json = try JSONSerialization.jsonObject(with:Data(line.utf8)) as? [String:Any],
                      let detail = json["detail"] as? [String:Any],
                      let digits = detail["challenge"] as? String, digits.count == 5,
                      digits.allSatisfy({ $0.isNumber }) else { stop("Owner PIN required · open web app"); return }
                let prompt = AVSpeechUtterance(string:"Repeat these numbers. "+digits.map { String($0) }.joined(separator:". "))
                prompt.voice = AVSpeechSynthesisVoice(language:"en-US")
                tts.speak(prompt)
                try await Task.sleep(nanoseconds:300_000_000)
                while tts.isSpeaking { try await Task.sleep(nanoseconds:50_000_000) }
                try await Task.sleep(nanoseconds:200_000_000)
                if session == id && turn == generation { challenge = (pcm,Date().addingTimeInterval(70)) }
                return
            }
        }
        guard (res as? HTTPURLResponse)?.statusCode == 200 else { throw URLError(.badServerResponse) }
        for try await line in lines.lines {
            guard session == id else { return }
            guard let obj = try JSONSerialization.jsonObject(with:Data(line.utf8)) as? [String:Any],
                  let b64 = obj["audio_base64"] as? String, !b64.isEmpty,
                  let data = Data(base64Encoded:b64) else { continue }
            let p = try AVAudioPlayer(data:data)
            playback = p
            p.play()
            while p.isPlaying { try await Task.sleep(nanoseconds:30_000_000) }
        }
    }
}
