package app.notebook;

import android.app.Activity;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.util.AtomicFile;
import android.webkit.JavascriptInterface;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;
import java.io.File;
import java.io.FileOutputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/** 수첩 화면(assets/index.html)을 보여 주고, 기록을 앱 안의 파일에 저장한다. */
public class MainActivity extends Activity {
  private static final int SAVE = 1, OPEN = 2;
  private WebView web;
  private String saving;
  private ValueCallback<Uri[]> opening;

  @Override protected void onCreate(Bundle state) {
    super.onCreate(state);
    web = new WebView(this);
    web.getSettings().setJavaScriptEnabled(true);
    web.getSettings().setTextZoom(100); // 글씨 크기는 수첩 안에서 고른다
    web.addJavascriptInterface(new Phone(), "Phone");
    web.setWebViewClient(new WebViewClient() {
      @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
        if (r.getUrl().toString().startsWith("https://")) open(new Intent(Intent.ACTION_VIEW, r.getUrl()));
        return true; // 수첩 화면에는 앱 안의 페이지만 띄운다
      }
    });
    web.setWebChromeClient(new WebChromeClient() {
      @Override public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> done, FileChooserParams p) {
        if (opening != null) opening.onReceiveValue(null);
        opening = done;
        Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*");
        try { startActivityForResult(i, OPEN); } catch (RuntimeException e) { opening = null; say("파일을 열 수 없어요"); return false; }
        return true;
      }
    });
    setContentView(web);
    web.loadUrl("file:///android_asset/index.html");
  }

  @Override public void onBackPressed() {
    web.evaluateJavascript("window.goBack?goBack():false", new ValueCallback<String>() {
      @Override public void onReceiveValue(String moved) { if (!"true".equals(moved)) moveTaskToBack(true); }
    });
  }

  @Override protected void onActivityResult(int code, int result, Intent data) {
    Uri uri = result == RESULT_OK && data != null ? data.getData() : null;
    if (code == OPEN && opening != null) {
      opening.onReceiveValue(uri == null ? null : new Uri[] {uri});
      opening = null;
    }
    if (code == SAVE && uri != null && saving != null) {
      try (OutputStream out = getContentResolver().openOutputStream(uri, "wt")) {
        out.write(saving.getBytes(StandardCharsets.UTF_8));
        say("파일로 보관했어요");
      } catch (Exception e) { say("파일로 보관하지 못했어요"); }
    }
    if (code == SAVE) saving = null;
  }

  private void open(Intent i) { try { startActivity(i); } catch (RuntimeException e) { say("열 수 없어요"); } }
  private void say(String s) { Toast.makeText(this, s, Toast.LENGTH_LONG).show(); }

  /** 화면의 자바스크립트가 부르는 것들 */
  class Phone {
    private File file(String key) { return new File(getFilesDir(), key.replaceAll("[^a-z-]", "") + ".json"); }
    private String read(File f) {
      try { return new String(new AtomicFile(f).readFully(), StandardCharsets.UTF_8); } catch (Exception e) { return ""; }
    }
    private void write(File f, String text) throws Exception {
      AtomicFile a = new AtomicFile(f);
      FileOutputStream out = a.startWrite();
      try { out.write(text.getBytes(StandardCharsets.UTF_8)); a.finishWrite(out); }
      catch (Exception e) { a.failWrite(out); throw e; }
    }
    @JavascriptInterface public String load(String key) { return read(file(key)); }
    @JavascriptInterface public String loadOld(String key) { return read(file(key + "-old")); }
    @JavascriptInterface public synchronized boolean save(String key, String text) {
      try {
        // 하루에 한 번, 그날 처음 고치기 전의 기록을 따로 남긴다
        File day = file(key + "-day");
        String today = new SimpleDateFormat("yyyy-MM-dd", Locale.US).format(new Date()), before = read(file(key));
        if (before.length() > 2 && !today.equals(read(day))) { write(file(key + "-old"), before); write(day, today); }
        write(file(key), text);
        return true;
      } catch (Exception e) { return false; }
    }
    @JavascriptInterface public void share(final String text) {
      runOnUiThread(new Runnable() { @Override public void run() {
        open(Intent.createChooser(new Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, text), "어디로 보낼까요?"));
      }});
    }
    @JavascriptInterface public void saveFile(final String name, final String text) {
      runOnUiThread(new Runnable() { @Override public void run() {
        saving = text;
        Intent i = new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("application/json").putExtra(Intent.EXTRA_TITLE, name);
        try { startActivityForResult(i, SAVE); } catch (RuntimeException e) { saving = null; say("파일로 보관할 수 없어요"); }
      }});
    }
  }
}
