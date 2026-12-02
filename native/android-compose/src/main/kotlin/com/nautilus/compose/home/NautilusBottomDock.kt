package com.nautilus.compose.home

import androidx.compose.animation.core.animateDpAsState
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.CutCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.*

enum class DockTab(val title: String) { Home("首页"), Plans("计划"), Room("学习室"), Library("学习库") }

private fun chamfer(cut: Dp) = CutCornerShape(topStart = cut, bottomEnd = cut)

@Composable
fun NautilusBottomDock(selected: DockTab, onSelect: (DockTab) -> Unit, isNight: Boolean, modifier: Modifier = Modifier) {
    Box(modifier.fillMaxWidth().navigationBarsPadding().padding(bottom = 20.dp), contentAlignment = Alignment.Center) {
        Box {
            Spacer(Modifier.matchParentSize().offset(4.dp, 4.dp).background(if (isNight) Color(0xFF04070B) else Color(0xFF1B2026), chamfer(11.dp)))
            Row(Modifier.background(if (isNight) Color(0xFF3A5674) else Color(0xFF171B20), chamfer(11.dp)).padding(2.dp)
                .background(if (isNight) Color(0xFF15202E) else Color.White, chamfer(9.dp)).padding(6.dp, 4.dp)
                .selectableGroup(), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                DockTab.entries.forEach { tab ->
                    val active = selected == tab
                    val width by animateDpAsState(if (active) 108.dp else 44.dp, label = "导航宽度")
                    Row(Modifier.width(width).height(46.dp).clip(chamfer(8.dp)).background(if (active) Color(0xFFD73520) else Color.Transparent)
                        .selectable(active, role = Role.Tab) { onSelect(tab) }, verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.Center) {
                        Icon(when(tab) {
                            DockTab.Home -> Icons.Outlined.Home
                            DockTab.Plans -> Icons.Outlined.EventNote
                            DockTab.Room -> Icons.Outlined.Forum
                            DockTab.Library -> Icons.Outlined.LocalLibrary
                        }, if (active) null else tab.title, Modifier.size(20.dp),
                            tint = if (active) Color.White else if (isNight) Color(0xFF90A4BA) else Color(0xFF5C6670))
                        if (active) Text(tab.title, Modifier.padding(start = 6.dp), maxLines = 1, softWrap = false,
                            fontSize = 13.sp, fontWeight = FontWeight.Bold, color = Color.White)
                    }
                }
            }
        }
    }
}
