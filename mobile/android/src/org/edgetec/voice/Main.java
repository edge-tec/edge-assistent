package org.edgetec.voice;

import android.app.Activity;
import android.content.Intent;
import android.os.*;
import android.widget.*;
import android.view.*;
import android.graphics.Color;
import android.text.InputType;

public class Main extends Activity {
    LinearLayout body;
    EditText password, code;
    TextView status;
    Button start, mute, stop;
    RadioGroup modes;
    RadioButton live;
    final Handler ui = new Handler(Looper.getMainLooper());
    int dp(int x){ return Math.round(getResources().getDisplayMetrics().density*x); }
    <T extends TextView> T add(T v,String t,int size) {
        v.setTextSize(size);
        v.setText(t);
        v.setTextColor(Color.rgb(15,35,59));
        body.addView(v);
        return v;
    }
    EditText field(String hint,int type) {
        EditText e=add(new EditText(this),"",17);
        e.setHint(hint);
        e.setInputType(type);
        e.setSaveEnabled(false);
        e.setSingleLine(true);
        return e;
    }
    public void onCreate(Bundle b) {
        super.onCreate(b);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        ScrollView page=new ScrollView(this);
        body=new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        body.setPadding(dp(24),dp(54),dp(24),dp(36));
        body.setBackgroundColor(Color.rgb(243,248,255));
        page.addView(body);
        setContentView(page);
        add(new TextView(this),"Edge Voice",31);
        add(new TextView(this),"assistent.edgetec.org",14);
        status=add(new TextView(this),"",18);
        status.setPadding(0,dp(24),0,dp(16));
        password=field("Assistant password",InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_PASSWORD);
        code=field("2FA code (if enabled)",InputType.TYPE_CLASS_NUMBER|InputType.TYPE_NUMBER_VARIATION_PASSWORD);
        modes=new RadioGroup(this);
        body.addView(modes);
        live=new RadioButton(this);
        live.setText("Gemini Live");
        live.setId(View.generateViewId());
        modes.addView(live);
        RadioButton hands=new RadioButton(this);
        hands.setText("Hands-Free বাংলা");
        hands.setId(View.generateViewId());
        modes.addView(hands);
        live.setChecked(true);
        add(new TextView(this),"কল চালু থাকলে স্ক্রিন লকেও মাইকের অডিও সার্ভারে যাবে। থামাতে Stop চাপুন।",15);
        start=add(new Button(this),"Start call",17);
        start.setBackgroundColor(Color.rgb(19,87,188));
        start.setTextColor(Color.WHITE);
        mute=add(new Button(this),"Mute",16);
        stop=add(new Button(this),"Stop",16);
        stop.setTextColor(Color.rgb(170,34,51));
        start.setOnClickListener(v->startCall());
        mute.setOnClickListener(v->startService(new Intent(this,Voice.class).setAction("mute")));
        stop.setOnClickListener(v->stopService(new Intent(this,Voice.class)));
    }
    void startCall(){
        if(Voice.running)return;
        if(password.length()==0){password.setError("Enter password");return;}
        if(checkSelfPermission(android.Manifest.permission.RECORD_AUDIO)!=0){
            requestPermissions(Build.VERSION.SDK_INT>=33?new String[]{"android.permission.RECORD_AUDIO","android.permission.POST_NOTIFICATIONS"}:new String[]{"android.permission.RECORD_AUDIO"},1);
            return;
        }
        start.setEnabled(false);
        startForegroundService(new Intent(this,Voice.class).setAction("start")
            .putExtra("pw",password.getText().toString()).putExtra("code",code.getText().toString()).putExtra("live",live.isChecked()));
        password.setText("");code.setText("");
    }
    public void onRequestPermissionsResult(int r,String[] p,int[] g){
        super.onRequestPermissionsResult(r,p,g);
        if(r==1 && g.length>0 && g[0]==0)startCall();
    }
    final Runnable update=new Runnable(){
        public void run(){
            status.setText(Voice.muted && Voice.running?"Mic muted":Voice.state);
            start.setEnabled(!Voice.running);
            mute.setEnabled(Voice.running);stop.setEnabled(Voice.running);
            mute.setText(Voice.muted?"Unmute":"Mute");
            ui.postDelayed(this,500);
        }
    };
    protected void onResume(){super.onResume();update.run();}
    protected void onPause(){ui.removeCallbacks(update);super.onPause();}
}
