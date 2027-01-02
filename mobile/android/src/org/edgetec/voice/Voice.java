package org.edgetec.voice;

import android.app.*;
import android.content.*;
import android.media.*;
import android.media.audiofx.AcousticEchoCanceler;
import android.os.*;
import android.util.Base64;
import android.speech.tts.TextToSpeech;
import android.speech.tts.UtteranceProgressListener;
import java.io.*;
import java.nio.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;
import okhttp3.*;
import okio.ByteString;
import org.json.JSONObject;

public class Voice extends Service {
    static final String HOST="https://assistent.edgetec.org";
    static volatile String state="কল শুরু করুন";
    static volatile boolean running, muted;
    final OkHttpClient http=new OkHttpClient.Builder().followRedirects(false).retryOnConnectionFailure(false)
        .pingInterval(15,TimeUnit.SECONDS).readTimeout(90,TimeUnit.SECONDS).build();
    final String session=UUID.randomUUID().toString();
    volatile boolean closed;
    volatile int muteVersion;
    volatile WebSocket socket;
    volatile byte[] challengeQuestion;
    volatile long challengeUntil;
    PowerManager.WakeLock lock;
    Thread worker;
    NotificationManager notifications;
    AudioManager manager;
    AudioFocusRequest focus;
    AudioAttributes attrs=new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build();
    public IBinder onBind(Intent intent){return null;}
    PendingIntent command(String action,int id){
        return PendingIntent.getService(this,id,new Intent(this,Voice.class).setAction(action),PendingIntent.FLAG_IMMUTABLE);
    }
    Notification note(){
        return new Notification.Builder(this,"voice").setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle("Edge Voice").setContentText(muted?"Mic muted":state).setOngoing(true)
            .setContentIntent(PendingIntent.getActivity(this,0,new Intent(this,Main.class),PendingIntent.FLAG_IMMUTABLE))
            .addAction(new Notification.Action.Builder(null,muted?"Unmute":"Mute",command("mute",1)).build())
            .addAction(new Notification.Action.Builder(null,"Stop",command("stop",2)).build()).build();
    }
    synchronized void show(String s){if(!closed){state=s;notifications.notify(7,note());}}
    public int onStartCommand(Intent i,int flags,int id){
        String action=i==null?"":i.getAction();
        if("stop".equals(action)){stopSelf();return START_NOT_STICKY;}
        if("mute".equals(action)&&running){muted=!muted;muteVersion++;challengeQuestion=null;show(state);return START_NOT_STICKY;}
        if(running)return START_NOT_STICKY;
        if(!"start".equals(action)){stopSelf();return START_NOT_STICKY;}
        running=true;muted=false;state="Connecting…";
        notifications=getSystemService(NotificationManager.class);
        notifications.createNotificationChannel(new NotificationChannel("voice","Voice call",NotificationManager.IMPORTANCE_LOW));
        startForeground(7,note());
        manager=getSystemService(AudioManager.class);
        focus=new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN).setAudioAttributes(attrs)
            .setOnAudioFocusChangeListener(change->{if(change<0){show("Audio interrupted · start again");stopSelf();}}).build();
        if(manager.requestAudioFocus(focus)!=AudioManager.AUDIOFOCUS_REQUEST_GRANTED){show("Audio busy");stopSelf();return START_NOT_STICKY;}
        lock=getSystemService(PowerManager.class).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK,"EdgeVoice:call");
        lock.acquire();
        worker=new Thread(()->call(i),"EdgeVoice");
        worker.start();
        return START_NOT_STICKY;
    }
    public synchronized void onDestroy(){
        closed=true;running=false;muted=false;
        if(socket!=null)socket.cancel();
        http.dispatcher().cancelAll();
        if(worker!=null)worker.interrupt();
        if(lock!=null && lock.isHeld())lock.release();
        if(focus!=null)manager.abandonAudioFocusRequest(focus);
        if(state.startsWith("Listening")||state.startsWith("Gemini")||state.startsWith("Connecting")||state.startsWith("Answering"))state="Call ended";
        stopForeground(STOP_FOREGROUND_REMOVE);
        super.onDestroy();
    }
    String login(Intent i)throws Exception{
        JSONObject obj=new JSONObject().put("password",i.getStringExtra("pw")).put("code",i.getStringExtra("code"));
        i.removeExtra("pw");i.removeExtra("code");
        Request req=new Request.Builder().url(HOST+"/auth/login").post(RequestBody.create(obj.toString(),MediaType.get("application/json"))).build();
        try(Response res=http.newCall(req).execute()){
            if(!res.isSuccessful())throw new SecurityException();
            return new JSONObject(res.body().string()).getString("access_token");
        }
    }
    void call(Intent i){
        AudioRecord mic=null;
        AcousticEchoCanceler echo=null;
        try{
            String token=login(i);
            if(closed)return;
            int min=AudioRecord.getMinBufferSize(16000,16,2);
            mic=new AudioRecord(MediaRecorder.AudioSource.VOICE_COMMUNICATION,16000,16,2,Math.max(6400,min*2));
            if(AcousticEchoCanceler.isAvailable()){
                echo=AcousticEchoCanceler.create(mic.getAudioSessionId());
                if(echo!=null)echo.setEnabled(true);
            }
            mic.startRecording();
            if(i.getBooleanExtra("live",true)){
                int failures=0;
                while(!closed){
                    long since=SystemClock.elapsedRealtime();
                    int outcome=live(token,mic);
                    if(closed || outcome==2)return;
                    if(outcome==1)break;
                    if(SystemClock.elapsedRealtime()-since>60000)failures=0;
                    if(++failures>5){show("Live disconnected · start again");return;}
                    show("Connecting again…");Thread.sleep(1000L*failures);
                }
            }
            hands(token,mic);
        }catch(SecurityException e){show("Check login and microphone permission");}
        catch(Exception e){show("Connection or audio failed · start again");}
        finally{
            if(echo!=null)echo.release();
            if(mic!=null)mic.release();
            if(!closed)stopSelf();
        }
    }
    int live(String token,AudioRecord mic)throws Exception{
        AudioTrack speaker=new AudioTrack.Builder().setAudioAttributes(attrs).setAudioFormat(new AudioFormat.Builder()
            .setSampleRate(24000).setChannelMask(AudioFormat.CHANNEL_OUT_MONO).setEncoding(2).build())
            .setBufferSizeInBytes(Math.max(24000,AudioTrack.getMinBufferSize(24000,4,2))).build();
        AtomicBoolean ready=new AtomicBoolean(),done=new AtomicBoolean();
        int[] result={0};
        speaker.play();
        long start=SystemClock.elapsedRealtime();
        WebSocketListener listener=new WebSocketListener(){
            public synchronized void onMessage(WebSocket w,String raw){
                if(done.get()||closed)return;
                try{
                    String type=new JSONObject(raw).optString("type");
                    switch(type){
                        case "ready":ready.set(true);show("Gemini Live · listening");break;
                        case "interrupted":speaker.pause();speaker.flush();speaker.play();break;
                        case "speaker_guard":case "switch_to_handsfree":result[0]=1;done.set(true);break;
                        case "error":case "reconnect_required":done.set(true);break;
                    }
                }catch(Exception e){done.set(true);}
            }
            public synchronized void onMessage(WebSocket w,ByteString b){
                if(!closed&&!done.get())speaker.write(b.toByteArray(),0,b.size());
            }
            public void onFailure(WebSocket w,Throwable t,Response r){done.set(true);}
            public void onClosing(WebSocket w,int c,String why){
                if(c==4401){result[0]=2;show("Sign in again");}
                done.set(true);
            }
        };
        socket=http.newWebSocket(new Request.Builder().url(HOST+"/voice/live/ws?voice=gemini%3AFola")
            .header("Authorization","Bearer "+token).build(),listener);
        try{
            byte[] frame=new byte[1280];
            while(!closed&&!done.get()){
                int n=mic.read(frame,0,frame.length);
                if(n<=0)throw new IOException();
                if(!ready.get()){if(SystemClock.elapsedRealtime()-start>30000)break;continue;}
                if(muted)Arrays.fill(frame,(byte)0);
                if(socket.queueSize()>64000 || !socket.send(ByteString.of(frame,0,n)))break;
            }
            return result[0];
        }finally{
            done.set(true);socket.cancel();
            synchronized(listener){speaker.release();}
        }
    }
    static byte[] wav(byte[] pcm){
        return ByteBuffer.allocate(44+pcm.length).order(ByteOrder.LITTLE_ENDIAN)
            .putInt(0x46464952).putInt(36+pcm.length).putInt(0x45564157).putInt(0x20746d66)
            .putInt(16).putShort((short)1).putShort((short)1).putInt(16000).putInt(32000)
            .putShort((short)2).putShort((short)16).putInt(0x61746164).putInt(pcm.length).put(pcm).array();
    }
    void announce(String digits)throws Exception{
        CountDownLatch init=new CountDownLatch(1), finish=new CountDownLatch(1);
        AtomicBoolean ok=new AtomicBoolean(false);
        TextToSpeech tts=new TextToSpeech(this,code->{ok.set(code==TextToSpeech.SUCCESS);init.countDown();});
        try{
            if(!init.await(6,TimeUnit.SECONDS)||!ok.get()||closed)throw new IOException();
            tts.setLanguage(Locale.US);
            tts.setAudioAttributes(attrs);
            tts.setOnUtteranceProgressListener(new UtteranceProgressListener(){
                public void onStart(String id){}
                public void onDone(String id){finish.countDown();}
                public void onError(String id){ok.set(false);finish.countDown();}
            });
            StringBuilder prompt=new StringBuilder("Repeat these numbers. ");
            for(char digit:digits.toCharArray())prompt.append(digit).append(". ");
            if(tts.speak(prompt,TextToSpeech.QUEUE_FLUSH,null,"challenge")==TextToSpeech.ERROR
                || !finish.await(16,TimeUnit.SECONDS)||!ok.get())throw new IOException();
            Thread.sleep(200);
        }finally{tts.stop();tts.shutdown();}
    }
    void hands(String token,AudioRecord mic)throws Exception{
        short[] frame=new short[640];
        ByteArrayOutputStream pcm=new ByteArrayOutputStream();
        show("Listening · Hands-Free");
        int quiet=0,loud=0,version=muteVersion;
        while(!closed){
            int n=mic.read(frame,0,frame.length);
            if(n<=0)throw new IOException();
            if(muted||version!=muteVersion){pcm.reset();quiet=loud=0;version=muteVersion;continue;}
            double sum=0;
            for(int k=0;k<n;k++)sum+=frame[k]*frame[k];
            if(sum/n>420*420){loud++;quiet=0;}else quiet++;
            if(loud==0)continue;
            for(int k=0;k<n;k++){pcm.write(frame[k]);pcm.write(frame[k]>>8);}
            if(quiet<19 && pcm.size()<800000)continue;
            if(loud>=5&&!muted&&!closed&&version==muteVersion){
                mic.stop();
                show("Answering…");
                byte[] current=wav(pcm.toByteArray());
                byte[] original=challengeQuestion;
                challengeQuestion=null;
                if(original!=null && SystemClock.elapsedRealtime()>=challengeUntil){
                    show("Verification expired · start again");return;
                }
                MultipartBody.Builder form=new MultipartBody.Builder().setType(MultipartBody.FORM)
                    .addFormDataPart("session_id",session)
                    .addFormDataPart("audio","voice.wav",RequestBody.create(original==null?current:original,MediaType.get("audio/wav")));
                if(original!=null)form.addFormDataPart("proof","proof.wav",RequestBody.create(current,MediaType.get("audio/wav")));
                RequestBody body=form.build();
                Request req=new Request.Builder().url(HOST+"/voice/chat_audio_stream").header("Authorization","Bearer "+token).post(body).build();
                try(Response res=http.newCall(req).execute()){
                    if(res.code()==428 && original==null){
                        JSONObject detail=new JSONObject(res.body().string()).optJSONObject("detail");
                        String digits=detail==null?"":detail.optString("challenge");
                        if(!digits.matches("[0-9]{5}")){show("Owner PIN required · open web app");return;}
                        announce(digits);
                        if(closed)return;
                        challengeUntil=SystemClock.elapsedRealtime()+70000;
                        if(!muted && muteVersion==version)challengeQuestion=current;
                    }else if(!res.isSuccessful()){
                        show(res.code()==428||res.code()==403?"Owner verification required · open web app":"Request failed · "+res.code());
                        return;
                    }
                    String line;
                    while(res.isSuccessful()&&!closed&&(line=res.body().source().readUtf8Line())!=null){
                        if(line.isEmpty())continue;
                        String data=new JSONObject(line).optString("audio_base64");
                        if(!data.isEmpty())play(Base64.decode(data,Base64.DEFAULT));
                    }
                }
                if(closed)return;
                mic.startRecording();show(challengeQuestion==null?"Listening · Hands-Free":"Listening · repeat the code");
            }
            pcm.reset();quiet=loud=0;
        }
    }
    void play(byte[] bytes)throws Exception{
        MediaPlayer p=new MediaPlayer();
        try{
            p.setAudioAttributes(attrs);
            p.setDataSource(new MediaDataSource(){
                public int readAt(long pos,byte[] b,int off,int len){
                    if(pos>=bytes.length)return -1;
                    int count=Math.min(len,bytes.length-(int)pos);
                    System.arraycopy(bytes,(int)pos,b,off,count);return count;
                }
                public long getSize(){return bytes.length;}
                public void close(){}
            });
            p.prepare();if(closed)return;p.start();
            while(!closed && p.isPlaying())Thread.sleep(35);
        }finally{p.release();}
    }
}
