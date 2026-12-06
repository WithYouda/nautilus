package com.nautilus.compose.settings

import androidx.compose.animation.core.*
import androidx.compose.foundation.Canvas
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.PathMeasure
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.scale
import com.nautilus.compose.home.polygon
import com.nautilus.compose.home.reducedMotion
import androidx.compose.ui.platform.LocalContext
import com.nautilus.compose.theme.resolveStudyReadingFont
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.boundsInRoot
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.*
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import com.nautilus.compose.home.ThemeTransitionMode
import com.nautilus.compose.hub.DissolveExitBox
import com.nautilus.compose.ports.*
import com.nautilus.compose.room.ComposerGlass
import com.nautilus.compose.room.StudyBrand
import dev.chrisbanes.haze.hazeSource
import dev.chrisbanes.haze.rememberHazeState
import com.nautilus.compose.theme.*
import kotlinx.coroutines.*
import kotlin.math.*
import kotlin.random.Random

internal const val TransitionKey = "nautilus.ui.transition"
internal const val LiquidSoundKey = "nautilus.ui.liquidAudio"
internal fun roomAppearanceKey(session:HostSessionSnapshot) = "nautilus.study-room.theme.v1:" + (session.ownerId ?: "device")

private fun readObject(port:HostAppControlPort,key:String):JsonObject =
    runCatching { JsonParser.parseString(port.readNativePreference(key)).asJsonObject }.getOrElse { JsonObject() }

internal fun setRoomImmersiveMode(control: HostAppControlPort, session: HostSessionSnapshot, enabled: Boolean) {
    val key = roomAppearanceKey(session)
    val data = readObject(control, key)
    data.addProperty("immersiveMode", enabled)
    control.writeNativePreference(key, data.toString())
}

@Composable
internal fun DisplayAppearance(session:HostSessionSnapshot, control:HostAppControlPort, toggle:(Offset)->Unit) {
    var mode by remember { mutableStateOf(ThemeTransitionMode.fromPreference(control.readNativePreference(TransitionKey)).wire) }
    var audio by remember { mutableStateOf(readObject(control,LiquidSoundKey)) }
    var anchor by remember { mutableStateOf(Offset.Zero) }
    val enabled = audio["enabled"]?.asBoolean ?: false
    val volume = (audio["volume"]?.asFloat ?: .55f).coerceIn(0f,1f)
    var shown by rememberSaveable { mutableStateOf(false) }
    var playback by remember { mutableStateOf<Job?>(null) }
    val scope = rememberCoroutineScope()
    val labels = mapOf("t1" to "光源棱镜扩散波","t2" to "16 密刃斜切翻幕","t4" to "斜轴双扉折闸","t5" to "液体倾泻")
    fun play() { playback?.cancel(); playback=scope.launch { playSettingsPour(!session.isNight,volume) } }
    fun audioChange(next:JsonObject) {audio=next;control.writeNativePreference(LiquidSoundKey,next.toString())}
    Box(Modifier.fillMaxWidth().onGloballyPositioned { anchor=it.boundsInRoot().center }) {
        SettingsRow("显示外观",if(session.isNight) Icons.Outlined.DarkMode else Icons.Outlined.LightMode,
            if(session.isNight) "黑夜模式" else "白天模式") {
            if(mode=="t5" && enabled) play()
            toggle(anchor)
        }
    }
    SettingsRow("昼夜切换动画", Icons.Outlined.Layers, labels.getValue(mode)){shown=!shown}
    if(shown) {
        labels.forEach { (id,name) ->
            AppearanceOption(name,id==mode) { mode=id;control.writeNativePreference(TransitionKey,id) }
        }
        if(mode=="t5") {
            Row(verticalAlignment=Alignment.CenterVertically) {
                Text("液体音效",Modifier.weight(1f))
                Switch(enabled,{audioChange(audio.deepCopy().apply { addProperty("enabled",it) }); if(!it) playback?.cancel()})
            }
            AppearanceRange("音量",volume*100,0f..100f,1f,"%"){audioChange(audio.deepCopy().apply {addProperty("volume",it/100)})}
            OutlinedButton({play()}){Text("试听")}
        }
    }
}

/** Short locally synthesized pour, with a falling droplet, flowing water and settling chime. */
internal suspend fun playSettingsPour(toNight:Boolean, volume:Float) = withContext(Dispatchers.IO) {
    if(volume<=0f) return@withContext
    val rate=22050
    val duration=1.26
    val samples=ShortArray((rate*duration).toInt())
    val rnd=Random(42)
    var phase=0.0; var flow=0.0
    val pitch=if(toNight) 320.0 else 510.0
    for(i in samples.indices){
        val t=i.toDouble()/rate
        phase+=2*PI*pitch*(1.15-.52*(t/.11).coerceIn(0.0,1.0))/rate
        val onset=sin(phase)*min(1.0,t/.015)*exp(-36*t)
        flow=.83*flow+.17*(2*rnd.nextDouble()-1)
        val stream=flow*min(1.0,t/.14)*((1.07-t)/.15).coerceIn(0.0,1.0)
        val splash=(0..2).sumOf { j ->
            val s=t-.28-.033*j
            if(s in 0.0..0.1) sin(2*PI*pitch*(.88+j*.2)*s*(1+2*s))*sin(PI*s/.1)*exp(-23*s)*.38 else 0.0
        }
        val end=(t-1.05).coerceAtLeast(0.0)
        val settle=sin(2*PI*(if(toNight) 392.0 else 659.0)*end)*min(1.0,end/.02)*exp(-24*end)*.35
        samples[i]=((onset+stream+splash+settle)*volume*9500).toInt().coerceIn(-32768,32767).toShort()
    }
    val track = runCatching { AudioTrack.Builder().setAudioAttributes(AudioAttributes.Builder()
        .setUsage(AudioAttributes.USAGE_ASSISTANCE_SONIFICATION).setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build())
        .setAudioFormat(AudioFormat.Builder().setEncoding(AudioFormat.ENCODING_PCM_16BIT).setSampleRate(rate)
            .setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build()).setTransferMode(AudioTrack.MODE_STATIC)
        .setBufferSizeInBytes(samples.size*2).build() }.getOrNull() ?: return@withContext
    try {
        if(track.write(samples,0,samples.size)>0){track.play();delay((duration*1000).toLong())}
    } finally {track.release()}
}

@Composable private fun AppearanceOption(label:String,selected:Boolean,font:FontFamily?=null,click:()->Unit) {
    Row(Modifier.fillMaxWidth().clickable(role=Role.RadioButton,onClick=click).heightIn(min=44.dp)
        .padding(horizontal=10.dp),verticalAlignment=Alignment.CenterVertically) {
        Text(label,Modifier.weight(1f),fontFamily=font)
        if(selected) Icon(Icons.Outlined.Check,"已选中",Modifier.size(18.dp))
    }
}

@Composable private fun AppearanceRange(label:String,value:Float,range:ClosedFloatingPointRange<Float>,step:Float,unit:String,
                                       preview: ((Float) -> Unit)? = null, save:(Float)->Unit) {
    var local by remember(value) { mutableFloatStateOf(value.coerceIn(range)) }
    val decimals=when {step>=1 -> 0; step==.5f || step==.1f -> 1; else -> 2}
    Column {
        Row {Text(label,Modifier.weight(1f));Text(java.lang.String.format(java.util.Locale.ROOT,"%."+decimals+"f",local)+unit)}
        Slider(local,{
            local=(range.start+round((it-range.start)/step)*step).coerceIn(range)
            preview?.invoke(local)
        },valueRange=range,
            onValueChangeFinished={save(local)})
    }
}

private val appearanceFonts=mapOf("editorial-serif" to "书卷衬线","lxgw-wenkai" to "清雅文楷",
    "modern-sans" to "现代无衬","classic-editorial" to "典籍仿宋")
private val staticLights = mapOf("S1" to "纯白冷玉光", "S3" to "暖纸柔烛光", "S5" to "呼吸珍珠白光")
private val fluidStyles = mapOf("swirl" to "旋涡水彩", "tide" to "潮汐丝绸流", "aurora" to "深海极光脉动")
private val appearanceMotions=mapOf("auto" to "跟随当前模型","claude" to "Claude","openai" to "OpenAI",
    "deepseek" to "DeepSeek","gemini" to "Gemini","qwen" to "通义千问","grok" to "Grok","kimi" to "Kimi","nautilus" to "学海无涯")

@Composable internal fun RoomAppearance(session:HostSessionSnapshot,control:HostAppControlPort) {
    val key=roomAppearanceKey(session)
    var data by remember(key, session.immersiveMode) {mutableStateOf(readObject(control,key))}
    val defaults=remember {JsonObject().apply {
        addProperty("fontId","editorial-serif");addProperty("size",16);addProperty("track",0);addProperty("leading",1.78)
        addProperty("transparency",78);addProperty("frost",35);addProperty("glow","G3")
        addProperty("roomBgDay", "B1");addProperty("roomBgNight", "B6");addProperty("staticLight", "S1")
        addProperty("glowSpeed", 1f);addProperty("g3Fluid", "swirl")
        addProperty("animation","auto");addProperty("deleteSpeed",1.5);addProperty("immersiveMode",false)
    }}
    fun v(k:String) = data[k]?.takeIf {it.isJsonPrimitive} ?: defaults[k]
    fun save(next:JsonObject){ data=next;control.writeNativePreference(key,next.toString()) }
    fun set(k:String,value:String){save(data.deepCopy().apply {addProperty(k,value)})}
    fun set(k:String,value:Float){save(data.deepCopy().apply {addProperty(k,value)})}
    var tab by rememberSaveable {mutableIntStateOf(0)}
    var sample by rememberSaveable {mutableIntStateOf(0)}
    var night by rememberSaveable(key) { mutableStateOf(session.isNight) }
    var previewThinking by rememberSaveable { mutableStateOf(false) }
    var previewSpeed by remember(key, session.glowSpeed) { mutableFloatStateOf(session.glowSpeed) }
    val previewSession = session.copy(isNight = night, glowSpeed = previewSpeed)
    val material = studyRoomMaterial(previewSession)
    var dissolve by remember {mutableStateOf(false)}
    Column(Modifier.fillMaxWidth().toggleable(session.immersiveMode, role = Role.Switch) {
        setRoomImmersiveMode(control, session, it)
    }.padding(vertical = 6.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("沉浸简洁模式", Modifier.weight(1f), fontWeight = FontWeight.SemiBold)
            Switch(checked = session.immersiveMode, onCheckedChange = null)
        }
        Text("默认隐藏思考胶囊与回答操作，双击回答浮起选字与展开思考",
            fontSize = 12.sp, color = LocalNautilusColors.current.inkSecondary)
    }
    Row(verticalAlignment=Alignment.CenterVertically) {
        Text("实时预览",Modifier.weight(1f),fontWeight=FontWeight.Bold)
        TextButton({ save(defaults.deepCopy()) }){Text("恢复默认")}
        IconButton({night=!night}){Icon(if(night) Icons.Outlined.DarkMode else Icons.Outlined.LightMode,"切换预览昼夜")}
    }
    StudyRoomMaterialTheme(material) {
        val c = material.colors
        val font=resolveStudyReadingFont(LocalContext.current, v("fontId").asString)
        val size=v("size").asFloat
        val haze = rememberHazeState(blurEnabled = android.os.Build.VERSION.SDK_INT >= 31)
        Box(Modifier.fillMaxWidth()) {
            Spacer(Modifier.matchParentSize().hazeSource(haze).roomMaterialBackground(material))
            Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Row {listOf("输入框","对话","公式").forEachIndexed {i,s -> TextButton({sample=i}){Text(s,fontWeight=if(sample==i) FontWeight.Bold else FontWeight.Normal)}}}
                if (sample == 0) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        listOf(false to "静态光", true to "思考光").forEach { (thinking, label) ->
                            TextButton({ previewThinking = thinking }) {
                                Text(label, fontWeight = if (previewThinking == thinking) FontWeight.Bold else FontWeight.Normal)
                            }
                        }
                    }
                    Box(Modifier.fillMaxWidth().height(58.dp), contentAlignment = Alignment.CenterStart) {
                        ComposerGlass(previewSession, haze, 29.dp, previewThinking)
                        Text("继续提问…", Modifier.padding(horizontal = 18.dp), fontSize = size.sp, color = c.ink, fontFamily = font)
                    }
                } else {
                    Row(verticalAlignment=Alignment.CenterVertically) {
                        PreviewBrand(v("animation").asString)
                        Text("正在思考",Modifier.padding(start=6.dp),color=c.ink,fontSize=13.sp)
                    }
                    Text(if(sample==1) "让第二个点沿着曲线靠近第一个点，割线就逐渐贴近这一点的切线。" else "s(t) = 5t²\nv(t) = s′(t) = 10t\nv(2) = 20 m/s",
                        fontSize=size.sp,lineHeight=(size*v("leading").asFloat).sp,letterSpacing=v("track").asFloat.sp,
                        color=c.ink,fontFamily=if(sample==2) FontFamily.Monospace else font)
                }
            }
        }
    }
    Row {listOf("背景与光效","动效","字体排版").forEachIndexed {i,s -> TextButton({tab=i;sample=if(i==0) 0 else 1}){
        Text(s,fontWeight=if(tab==i) FontWeight.Bold else FontWeight.Normal)
    }}}
    when(tab) {
        0 -> {
            RoomMaterialPicker("日间背景", studyRoomMaterial(session, night = false)) { set("roomBgDay", it); night = false }
            RoomMaterialPicker("夜间背景", studyRoomMaterial(session, night = true)) { set("roomBgNight", it); night = true }
            TextButton(onClick = {
                save(data.deepCopy().apply {
                    addProperty("roomBgDay", "B2")
                    addProperty("roomBgNight", "B7")
                    addProperty("staticLight", "S3")
                })
                sample = 0
                previewThinking = false
            }) { Text("搭配古籍温纸、古墨黑纸与柔烛光") }
            AppearanceRange("输入框透明度",v("transparency").asFloat,45f..92f,1f,"%"){set("transparency",it)}
            AppearanceRange("毛玻璃效果强度",v("frost").asFloat,0f..100f,5f,"%"){set("frost",it)}
            AppearancePicker("静态光效", session.staticLight, staticLights) {
                set("staticLight", it); sample = 0; previewThinking = false
            }
            AppearancePicker("思考光效", session.composerGlow, mapOf("G3" to "流体光晕","G1" to "红蓝流光刃","off" to "关闭光效")) {
                set("glow", it); sample = 0; previewThinking = true
            }
            if (session.composerGlow == "G3") {
                AppearancePicker("流体节奏", session.g3Fluid, fluidStyles) {
                    set("g3Fluid", it); sample = 0; previewThinking = true
                }
            }
            AppearanceRange("光效流动速度", session.glowSpeed, .3f..2.5f, .1f, "×",
                preview = { previewSpeed = it }) { set("glowSpeed", it) }
            Row {
                listOf(.5f, 1f, 1.5f, 2f).forEach { speed ->
                    TextButton({ set("glowSpeed", speed) }, Modifier.weight(1f)) {
                        Text("${speed}×", fontWeight = if (abs(speed - session.glowSpeed) < .05f) FontWeight.Bold else FontWeight.Normal)
                    }
                }
            }
        }
        1 -> {
            val speed=v("deleteSpeed").asFloat
            AppearanceRange("删除动效速度",speed,.5f..3f,.25f,"×"){set("deleteSpeed",it)}
            DissolveExitBox(dissolve,speed,{dissolve=false}) {OutlinedButton({dissolve=true},enabled=!dissolve){Text("试播删除动效")}}
            AppearancePicker("思考动画",v("animation").asString,appearanceMotions){set("animation",it)}
        }
        2 -> {
            AppearancePicker("阅读字形",v("fontId").asString,appearanceFonts,readingFonts=true){set("fontId",it)}
            AppearanceRange("字体大小",v("size").asFloat,13f..22f,.5f,""){set("size",it)}
            AppearanceRange("字间距",v("track").asFloat,-.4f..1.6f,.1f,""){set("track",it)}
            AppearanceRange("行间距",v("leading").asFloat,1.4f..2.25f,.01f,""){set("leading",it)}
        }
    }
}

@Composable
private fun RoomMaterialPicker(label: String, selected: StudyRoomMaterial, select: (String) -> Unit) {
    var open by remember { mutableStateOf(false) }
    SettingsRow(label, value = selected.label) { open = !open }
    if (open) studyRoomMaterials.filter { it.night == selected.night }.forEach { material ->
        Row(Modifier.fillMaxWidth().clickable(role = Role.RadioButton) {
            select(material.id)
            open = false
        }.heightIn(min = 48.dp).padding(horizontal = 10.dp), verticalAlignment = Alignment.CenterVertically) {
            val shape = RoundedCornerShape(8.dp)
            Spacer(Modifier.size(30.dp).clip(shape).roomMaterialBackground(material))
            Text(material.label, Modifier.weight(1f).padding(start = 10.dp))
            if (material == selected) Icon(Icons.Outlined.Check, "已选中", Modifier.size(18.dp))
        }
    }
}

@Composable private fun AppearancePicker(label:String,value:String,choices:Map<String,String>,readingFonts:Boolean=false,select:(String)->Unit) {
    var open by remember {mutableStateOf(false)}
    SettingsRow(label,value=choices[value].orEmpty()){open=!open}
    if(open) choices.forEach { (k,name) -> AppearanceOption(name,k==value,if(readingFonts) resolveStudyReadingFont(LocalContext.current,k) else null){select(k);open=false} }
}

// The room icon renderer covers the other brands. These two paths use the original
// three-loop ribbon and three moving facets from study-thinking-motion.js.
@Composable private fun PreviewBrand(brand:String) {
    if (brand != "qwen" && brand != "grok") {
        StudyBrand(brand,true,Modifier.size(24.dp))
        return
    }
    val duration = if (brand=="qwen") 2700 else 1900
    val phase = if (reducedMotion()) remember(brand) { mutableFloatStateOf(if(brand=="qwen") .3f/2.7f else .55f/1.9f) }
        else rememberInfiniteTransition(label="品牌预览").animateFloat(0f,1f,
            infiniteRepeatable(tween(duration, easing=LinearEasing)),label="进度")
    val ink=LocalNautilusColors.current.ink
    Canvas(Modifier.size(24.dp)) {
        scale(size.width/64f,size.height/64f,Offset.Zero) {
            val t=phase.value
            if (brand=="qwen") {
                val ribbon=Path()
                for(i in 0..72) {
                    val u=i*PI/36
                    val bend=1+.16*cos(u-t*2*PI)
                    val x=(32+7.6*(sin(u)+2*bend*sin(2*u))).toFloat()
                    val y=(32+7.6*(cos(u)-2*bend*cos(2*u))).toFloat()
                    if(i==0) ribbon.moveTo(x,y) else ribbon.lineTo(x,y)
                }
                ribbon.close()
                val length=PathMeasure().apply {setPath(ribbon,true)}.length
                drawPath(ribbon,Color(0x508273ED),style=Stroke(3f))
                drawPath(ribbon,Color(0xFF6754D5),style=Stroke(5.4f,cap=StrokeCap.Round,
                    pathEffect=PathEffect.dashPathEffect(floatArrayOf(length*.54f,length*.46f),-t*length)))
            } else {
                fun ease(x:Float)=x*x*(3-2*x)
                fun impulse(offset:Float):Float {
                    val p=(t+1-offset)%1
                    return when {p<.16f->ease(p/.16f);p<.38f->1f;else->1-ease(((p-.38f)/.44f).coerceIn(0f,1f))}
                }
                val cut=impulse(0f);val upper=impulse(.13f);val lower=impulse(.22f)
                drawPath(polygon(8f,55f,29-6*cut,28+6*cut,45+12*cut,10-5*cut,36+7*cut,32-6*cut),ink)
                drawPath(polygon(8f,11f,19f,12f,22+9*upper,19+8*upper,18+8*upper,24+8*upper),ink)
                drawPath(polygon(44-8*lower,36-5*lower,56f,53f,46f,51f,40-8*lower,41-6*lower),ink)
            }
        }
    }
}
