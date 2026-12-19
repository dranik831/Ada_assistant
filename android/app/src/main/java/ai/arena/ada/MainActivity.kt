package ai.arena.ada

import android.app.Activity
import android.content.Intent
import android.media.MediaRecorder
import android.os.Bundle
import android.view.Gravity
import android.view.ViewGroup
import android.widget.*
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors

class MainActivity : Activity() {
    private val io = Executors.newSingleThreadExecutor()
    private lateinit var history: TextView
    private lateinit var input: EditText
    private var recorder: MediaRecorder? = null
    private var recording: File? = null
    private val prefs by lazy { getSharedPreferences("ada", MODE_PRIVATE) }
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val root = LinearLayout(this).apply { orientation = 1; setPadding(20, 30, 20, 16) }
        val config = EditText(this).apply { hint = "HTTPS адрес компьютера (например https://ada.example)"; setText(prefs.getString("url", "")); singleLine = true }
        val key = EditText(this).apply { hint = "Ключ доступа с компьютера"; setText(prefs.getString("key", "")); singleLine = true }
        val save = Button(this).apply { text = "Сохранить подключение"; setOnClickListener { prefs.edit().putString("url", config.text.toString().trim().trimEnd('/')).putString("key", key.text.toString().trim()).apply(); toast("Подключение сохранено") } }
        history = TextView(this).apply { text = "Ада · мобильный чат\nНастройте HTTPS адрес и ключ доступа выше."; textSize = 17 }
        val scroll = ScrollView(this).apply { addView(history) }
        input = EditText(this).apply { hint = "Сообщение Аде…" }
        val row = LinearLayout(this).apply { gravity = Gravity.CENTER_VERTICAL }
        row.addView(input, LinearLayout.LayoutParams(0, -2, 1f))
        row.addView(Button(this).apply { text = "Отправить"; setOnClickListener { send(input.text.toString()); input.text.clear() } })
        row.addView(Button(this).apply { text = "🎙"; contentDescription = "Записать голос"; setOnClickListener { toggleRecording() } })
        root.addView(config); root.addView(key); root.addView(save)
        root.addView(scroll, LinearLayout.LayoutParams(-1, 0, 1f)); root.addView(row)
        setContentView(root)
    }
    private fun toast(s: String) = runOnUiThread { Toast.makeText(this, s, Toast.LENGTH_LONG).show() }
    private fun append(who: String, text: String) = runOnUiThread { history.append("\n\n$who: $text") }
    private fun base() = prefs.getString("url", "")!!.trimEnd('/')
    private fun request(path: String, body: JSONObject): String {
        val c = (URL(base() + path).openConnection() as HttpURLConnection).apply { requestMethod="POST"; connectTimeout=15000; readTimeout=130000; doOutput=true; setRequestProperty("Authorization", "Bearer " + prefs.getString("key", "")); setRequestProperty("Content-Type", "application/json") }
        c.outputStream.use { it.write(body.toString().toByteArray()) }
        val response = (if (c.responseCode in 200..299) c.inputStream else c.errorStream).bufferedReader().use { it.readText() }
        val json = JSONObject(response); if (c.responseCode !in 200..299) error(json.optString("error", "Ошибка соединения")); return json.getString("text")
    }
    private fun send(text: String) {
        if (text.isBlank()) return
        append("Вы", text)
        io.execute { try { val answer=request("/api/mobile/chat", JSONObject().put("text", text)); append("Ада", answer) } catch(e: Exception) { append("Ошибка", e.message ?: "Нет связи") } }
    }
    private fun toggleRecording() {
        if (recorder != null) { try { recorder?.stop() } catch (_: Exception) { }; recorder?.release(); recorder=null; uploadRecording(); return }
        if (checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) != android.content.pm.PackageManager.PERMISSION_GRANTED) { requestPermissions(arrayOf(android.Manifest.permission.RECORD_AUDIO), 9); return }
        try { recording=File(cacheDir, "voice.wav"); recorder=MediaRecorder(this).apply { setAudioSource(MediaRecorder.AudioSource.MIC); setOutputFormat(MediaRecorder.OutputFormat.MPEG_4); setAudioEncoder(MediaRecorder.AudioEncoder.AAC); setOutputFile(recording!!.absolutePath); prepare(); start() }; toast("Запись… нажмите 🎙 ещё раз для отправки") } catch(e: Exception) { toast("Не удалось начать запись: ${e.message}") }
    }
    private fun uploadRecording() { val file=recording ?: return; append("Вы · голос", "обрабатывается на компьютере…"); io.execute { try {
        val boundary="AdaBoundary"; val c=URL(base()+"/api/mobile/voice").openConnection() as HttpURLConnection
        c.requestMethod="POST"; c.connectTimeout=15000; c.readTimeout=180000; c.doOutput=true
        c.setRequestProperty("Authorization", "Bearer "+prefs.getString("key", "")); c.setRequestProperty("Content-Type", "multipart/form-data; boundary=$boundary")
        c.outputStream.use { out -> out.write("--$boundary\r\nContent-Disposition: form-data; name=\"audio\"; filename=\"voice.m4a\"\r\nContent-Type: audio/mp4\r\n\r\n".toByteArray()); file.inputStream().use { it.copyTo(out) }; out.write("\r\n--$boundary--\r\n".toByteArray()) }
        val stream=if(c.responseCode in 200..299)c.inputStream else c.errorStream; val j=JSONObject(stream.bufferedReader().use{it.readText()}); if(c.responseCode !in 200..299) error(j.optString("error")); append("Распознано", j.optString("transcript")); append("Ада", j.getString("text"))
      } catch(e:Exception){append("Ошибка",e.message?:"Нет связи")} } }
    override fun onDestroy() { recorder?.release(); io.shutdown(); super.onDestroy() }
}
class AssistantActivity : Activity() { override fun onCreate(savedInstanceState: Bundle?) { super.onCreate(savedInstanceState); startActivity(Intent(this, MainActivity::class.java)); finish() } }
