package ai.arena.ada

import android.service.voice.VoiceInteractionSession
import android.service.voice.VoiceInteractionSessionService

class AdaSessionService : VoiceInteractionSessionService() {
    override fun onNewSession(args: android.os.Bundle?): VoiceInteractionSession = AdaSession(this)
}
private class AdaSession(service: android.content.Context) : VoiceInteractionSession(service) {
    override fun onShow(args: android.os.Bundle?, showFlags: Int) {
        startVoiceActivity(android.content.Intent(context, MainActivity::class.java).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK))
        finish()
    }
}
