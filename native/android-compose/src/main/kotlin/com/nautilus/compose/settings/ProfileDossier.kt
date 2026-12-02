package com.nautilus.compose.settings

import androidx.activity.compose.BackHandler
import androidx.compose.animation.core.*
import androidx.compose.foundation.*
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.layout.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.*
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.*
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.*
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import com.nautilus.compose.home.*
import com.nautilus.compose.ports.*
import com.nautilus.compose.theme.*
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch

@Composable
internal fun SettingsIndex(api: SettingsApi, session: HostSessionSnapshot, open: (String)->Unit) {
    var directory by remember { mutableStateOf<ProfileDirectory?>(null) }
    var attempt by remember { mutableIntStateOf(0) }
    var error by remember { mutableStateOf(false) }
    LaunchedEffect(api, attempt) {
        error = false
        try { directory = api.profiles() } catch (e: CancellationException) { throw e }
        catch (_: Exception) { error = true }
    }
    var expanded by remember { mutableStateOf(false) }
    val reduced = reducedMotion()
    val expansion by animateFloatAsState(if (expanded) 1f else 0f, if (reduced) snap() else tween(300), label = "展开档案")
    val active = expanded || expansion > 0f
    BackHandler(expanded) { expanded = false }
    val density = LocalDensity.current
    var top by remember { mutableFloatStateOf(0f) }
    var origin by remember { mutableFloatStateOf(0f) }
    Box(Modifier.fillMaxSize().onGloballyPositioned { origin = it.positionInRoot().y }) {
        Column(Modifier.fillMaxSize().then(if (active) Modifier.blur((4*expansion).dp) else Modifier)
            .verticalScroll(rememberScrollState(), enabled = !active).padding(16.dp)) {
            Box(Modifier.fillMaxWidth().height(86.dp).onGloballyPositioned { top = it.positionInRoot().y }) {
                if (!active) DossierCard(directory?.current, session.isNight, 0f, false,
                    { expanded = true }, { open("profiles") })
            }
            if (error) TextButton({ attempt++ }) { Text("档案读取失败，重试") }
            SectionRows(session, open)
            Spacer(Modifier.height(24.dp))
        }
        if (active) {
            Box(Modifier.matchParentSize().background(Color.Black.copy(alpha = .28f * expansion))
                .clickable { expanded = false }.semantics { contentDescription = "收起学习档案" })
            val y = with(density) { (top - origin).toDp() }
            Box(Modifier.offset(y = y.coerceAtLeast(0.dp)).padding(horizontal = 16.dp)
                .height(86.dp + 152.dp * expansion).fillMaxWidth()) {
                DossierCard(directory?.current, session.isNight, expansion, expanded,
                    { expanded = false }, { expanded = false; open("profiles") })
            }
        }
    }
}

@Composable
private fun DossierCard(profile: ProfileRecord?, night:Boolean, expansion:Float, expanded:Boolean,
                        toggle:()->Unit, switch:()->Unit) {
    val c = LocalNautilusColors.current
    val motion = expanded && !reducedMotion() && !LocalThemeFrozen.current
    var tilt by remember(motion) { mutableStateOf(Offset.Zero) }
    val rotation by androidx.compose.animation.core.animateOffsetAsState(tilt, spring(stiffness = 480f),label="档案倾角")
    val scan = if (motion) rememberInfiniteTransition(label="档案投影").animateFloat(0f,1f,
        infiniteRepeatable(tween(2100,easing=LinearEasing)),label="扫描线") else remember { mutableFloatStateOf(.5f) }
    val sensor = if (!motion) Modifier else Modifier.pointerInput(Unit) {
        detectDragGestures(onDragEnd={tilt=Offset.Zero},onDragCancel={tilt=Offset.Zero}) { change, _ ->
            change.consume()
            tilt = Offset((change.position.x/size.width*2-1).coerceIn(-1f,1f),(change.position.y/size.height*2-1).coerceIn(-1f,1f))
        }
    }
    val edge = if (night) Color(0xFF8496A8) else Color(0xFF8295A4)
    Box(Modifier.fillMaxSize().then(sensor)) {
        var plane by remember { mutableStateOf<LayoutCoordinates?>(null) }
        var target by remember { mutableStateOf(Rect.Zero) }
        Box(Modifier.fillMaxSize().graphicsLayer {
            rotationX = -rotation.y * 5
            rotationY = rotation.x * 6
            cameraDistance = density * 18
        }.onGloballyPositioned { plane = it }.drawWithCache {
            val f = expansion
            val height = 86f + 152f*f
            val wing = polygon(0f,0f,212f,0f,226f,15f*f,380f-4f*f,15f*f,380f-25f*f,height,0f,height)
            val plate = polygon(272f,18f,352f,18f,358f,24f,374f,24f,374f,84.6f,254f,84.6f)
            val under = polygon(282f,12f,380f,12f,380f,78f,264f,78f)
            val tab = polygon(0f,3f,10.5f,3f,10.5f,38f,0f,49f)
            onDrawBehind {
                scale(size.width/380f,size.height/height,Offset.Zero) {
                    drawPath(wing,c.card)
                    drawPath(wing,edge,style=Stroke(1f))
                    drawPath(tab,restTab(night))
                    if (f < 1f) {
                        drawPath(under,c.surface,alpha=1-f)
                        drawPath(plate,c.cardElevated,alpha=1-f)
                        drawPath(plate,edge,alpha=1-f,style=Stroke(1f))
                        drawRect(coral,Offset(364f,15f),Size(10f,3.2f),alpha=1-f)
                        drawLine(edge.copy(alpha=.5f*(1-f)),Offset(262f,78f),Offset(366f,78f))
                    }
                    if (f > 0f) clipPath(wing) {
                        drawPath(polygon(292f,58f,310f,58f,286f,238f,268f,238f),restTab(night).copy(alpha=.13f*f))
                        drawPath(polygon(322f,58f,370f,58f,348f,238f,300f,238f),restTab(night).copy(alpha=.08f*f))
                        repeat(9) { i -> drawLine(edge.copy(alpha=f),Offset(296+i*7f,36f),Offset(302.8f+i*7f,22f),1.2f) }
                    }
                }
            }
        }.clickable(role=Role.Button,onClick=toggle).semantics {
            contentDescription="学习档案"
            stateDescription=if(expanded) "已展开" else "已收起"
        }) {
            Column(Modifier.fillMaxWidth(if(expansion==0f) .63f else .93f)
                .padding(start=19.dp,top=if(expansion==0f) 17.dp else 10.dp,end=3.dp)) {
                Text(profile?.name ?: "学习档案",color=c.ink,fontSize=20.sp,fontWeight=FontWeight.Bold,maxLines=1,overflow=TextOverflow.Ellipsis)
                Text("学习档案",color=c.inkSecondary,fontSize=12.sp)
                if (expansion > .52f) {
                    HorizontalDivider(Modifier.padding(vertical=6.dp),color=c.line)
                    profile?.facts?.forEach { (label,value) ->
                        Row(Modifier.fillMaxWidth().heightIn(min=24.dp),verticalAlignment=Alignment.CenterVertically) {
                            Text(label,Modifier.width(68.dp),fontSize=13.sp,color=c.inkSecondary)
                            Text(value,Modifier.weight(1f),fontSize=13.sp,color=c.ink,maxLines=1,overflow=TextOverflow.Ellipsis)
                        }
                    }
                }
            }
            if (expanded && target.width > 0f) Canvas(Modifier.matchParentSize()) {
                val a = Offset(target.left, target.bottom)
                val b = Offset(target.right - 8.dp.toPx(),target.bottom)
                val left = Offset(target.center.x - target.width*.24f,size.height-2.dp.toPx())
                val right = Offset(target.center.x + target.width*.24f,left.y)
                drawPath(polygon(a.x,a.y,b.x,b.y,right.x,right.y,left.x,left.y),
                    Brush.verticalGradient(listOf(coral.copy(alpha=.08f),Color.Cyan.copy(alpha=.35f)),a.y,left.y))
                drawLine(coral,a,left,1.dp.toPx())
                drawLine(c.blue,b,right,1.dp.toPx())
                drawLine(c.blue,androidx.compose.ui.geometry.lerp(left,a,scan.value),androidx.compose.ui.geometry.lerp(right,b,scan.value),1.dp.toPx())
            }
            Box(Modifier.align(if (expansion==0f) Alignment.CenterEnd else Alignment.BottomEnd)
                .offset(x=if(expansion==0f) (-6).dp else (-28).dp,y=if(expansion==0f) 4.dp else (-19).dp)
                .fillMaxWidth(.29f).height(44.dp).onGloballyPositioned { node ->
                    plane?.takeIf { it.isAttached }?.let { target = it.localBoundingBoxOf(node,false) }
                }.then(if(!expanded) Modifier else Modifier.drawWithCache {
                    val d=8.dp.toPx()
                    val face=polygon(d,0f,size.width,0f,size.width-d,size.height,0f,size.height)
                    onDrawWithContent {
                        clipPath(face) {
                            drawPath(face,c.cardElevated)
                            this@onDrawWithContent.drawContent()
                            val y = scan.value * (size.height + 4.dp.toPx()) - 4.dp.toPx()
                            drawRect(Color.White.copy(alpha=.24f),Offset(0f,y),Size(size.width,3.dp.toPx()))
                        }
                        drawPath(face,c.blue,style=Stroke(1.dp.toPx()))
                    }
                }).clickable(role=Role.Button,onClick=switch),contentAlignment=Alignment.Center) {
                Text(if(expanded) "切换用户" else "⇄ 切换",fontSize=14.sp,fontWeight=FontWeight.Bold,color=c.ink)
            }
        }
    }
}

@Composable
internal fun ProfileManager(api:SettingsApi, control:HostAppControlPort, open:(String)->Unit) {
    var records by remember { mutableStateOf<ProfileDirectory?>(null) }
    var revision by remember { mutableIntStateOf(0) }
    var edit by remember { mutableStateOf<String?>(null) }
    var name by rememberSaveable { mutableStateOf("") }
    var switchNow by rememberSaveable { mutableStateOf(true) }
    var error by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    val scope=rememberCoroutineScope()
    LaunchedEffect(api,revision) {
        try { records=api.profiles(); error="" } catch(e:CancellationException){throw e}
        catch(_:Exception){error="暂时无法读取用户列表"}
    }
    fun submit(block:suspend ()->Unit) {
        if (busy) return
        busy=true
        scope.launch {
            try { error=""; block(); edit=null; revision++ } catch(e:CancellationException){throw e}
            catch(_:Exception){error="操作未完成，请重试"} finally {busy=false}
        }
    }
    if (records==null && error.isEmpty()) Text("正在读取…")
    records?.let { directory ->
        directory.records.forEach { p ->
            Row(Modifier.fillMaxWidth(), verticalAlignment=Alignment.CenterVertically) {
                TextButton({ submit { val r=api.switchProfile(p.id)
                    if(r["switched"].asBoolean) control.switchProfile(r["active_profile_id"].asString)
                } },Modifier.weight(1f),enabled=!busy && p.id!=directory.active) {
                    Text(p.name,Modifier.weight(1f)); Text(if(p.id==directory.active) "当前" else "切换")
                }
                IconButton({ edit=p.id; name=p.name },enabled=!busy) { Icon(Icons.Outlined.Edit,"修改${p.name}的名字") }
            }
        }
        if(edit==null) OutlinedButton({ edit=""; name=""; switchNow=true },enabled=!busy) { Text("创建新用户") }
        else {
            OutlinedTextField(name,{ name=it.take(24) },Modifier.fillMaxWidth(),singleLine=true,label={Text("用户名")},enabled=!busy)
            if(edit=="") Row(verticalAlignment=Alignment.CenterVertically) {
                Checkbox(switchNow,{switchNow=it},enabled=!busy); Text("创建后切换")
            }
            Row {
                TextButton({edit=null},enabled=!busy){ Text("取消") }
                Button({val id=edit ?: return@Button
                    submit {
                        if(id.isEmpty()) {
                            val r=api.createProfile(name,switchNow)
                            if(r["switched"].asBoolean) control.switchProfile(r["active_profile_id"].asString)
                        } else api.renameProfile(id,name)
                    }
                },enabled=!busy && name.isNotBlank()){Text(if(edit=="") "创建" else "保存")}
            }
        }
    }
    val importAvailable by produceState(false, api) {
        try { value = api.get("/api/initial-import").asJsonObject["available"].asBoolean }
        catch (e:CancellationException) { throw e }
        catch (_:Exception) { value = false }
    }
    if(importAvailable && edit == null) SettingsRow("从电脑导入数据"){open("import")}
    if(error.isNotEmpty()) { Text(error); if(records==null) TextButton({revision++}){Text("重试")} }
}
