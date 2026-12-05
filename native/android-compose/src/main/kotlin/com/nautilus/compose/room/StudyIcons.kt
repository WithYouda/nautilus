package com.nautilus.compose.room

import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.vector.*
import androidx.compose.ui.unit.dp

/** Paths from the approved Lucide artwork in its original 24-unit viewBox. */
internal object StudyIcons {
    private fun icon(name: String, vararg paths: String, filled: Boolean = false) =
        ImageVector.Builder(name, 24.dp, 24.dp, 24f, 24f).apply {
            for (data in paths) addPath(pathData = addPathNodes(data), stroke = SolidColor(Color.Black),
                fill = if (filled) SolidColor(Color.Black) else null,
                strokeLineWidth = 2f, strokeLineCap = StrokeCap.Round, strokeLineJoin = StrokeJoin.Round)
        }.build()
    val ArrowLeft by lazy { icon("ArrowLeft", "m12 19-7-7 7-7", "M19 12H5") }
    val Hand by lazy { icon("Hand", "M18 11V6a2 2 0 0 0 -2 -2a2 2 0 0 0 -2 2", "M14 10V4a2 2 0 0 0 -2 -2a2 2 0 0 0 -2 2v2", "M10 10.5V6a2 2 0 0 0 -2 -2a2 2 0 0 0 -2 2v8", "M18 8a2 2 0 1 1 4 0v6a8 8 0 0 1 -8 8h-2c-2.8 0-4.5-.86-5.99-2.34l-3.6-3.6a2 2 0 0 1 2.83-2.82L7 15") }
    val RotateCw by lazy { icon("RotateCw", "M21 12a9 9 0 1 1 -9 -9 9.75 9.75 0 0 1 6.74 2.74L21 8", "M21 3v5h-5") }
    val RotateCcw by lazy { icon("RotateCcw", "M3 12a9 9 0 1 0 9 -9 9.75 9.75 0 0 0 -6.74 2.74L3 8", "M3 3v5h5") }
    val Settings2 by lazy { icon("Settings2", "M20 7h-9", "M14 17H5", "M14 17a3 3 0 1 0 6 0a3 3 0 1 0 -6 0Z", "M4 7a3 3 0 1 0 6 0a3 3 0 1 0 -6 0Z") }
    val Code2 get() = CodeXml
    val Ellipsis by lazy { icon("Ellipsis", "M11 12a1 1 0 1 0 2 0a1 1 0 1 0 -2 0Z", "M18 12a1 1 0 1 0 2 0a1 1 0 1 0 -2 0Z", "M4 12a1 1 0 1 0 2 0a1 1 0 1 0 -2 0Z") }
    val Pencil by lazy { icon("Pencil", "M21.174 6.812a1 1 0 0 0 -3.986 -3.987L3.842 16.174a2 2 0 0 0 -.5 .83l-1.321 4.352a.5.5 0 0 0 .623 .622l4.353 -1.32a2 2 0 0 0 .83 -.497z", "m15 5 4 4") }
    val Copy by lazy { icon("Copy", "M10 8h10a2 2 0 0 1 2 2v10a2 2 0 0 1 -2 2h-10a2 2 0 0 1 -2 -2v-10a2 2 0 0 1 2 -2Z", "M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2") }
    val Check by lazy { icon("Check", "M20 6 9 17l-5-5") }
    val RefreshCw by lazy { icon("RefreshCw", "M3 12a9 9 0 0 1 9 -9 9.75 9.75 0 0 1 6.74 2.74L21 8", "M21 3v5h-5", "M21 12a9 9 0 0 1 -9 9 9.75 9.75 0 0 1 -6.74 -2.74L3 16", "M8 16H3v5") }
    val GitBranch by lazy { icon("GitBranch", "M15 6a9 9 0 0 0 -9 9V3", "M15 6a3 3 0 1 0 6 0a3 3 0 1 0 -6 0Z", "M3 18a3 3 0 1 0 6 0a3 3 0 1 0 -6 0Z") }
    val CircleAlert by lazy { icon("CircleAlert", "M2 12a10 10 0 1 0 20 0a10 10 0 1 0 -20 0Z", "M12 8L12 12", "M12 16L12.01 16") }
    val CodeXml by lazy { icon("CodeXml", "m18 16 4-4-4-4", "m6 8-4 4 4 4", "m14.5 4-5 16") }
    val PanelsTopLeft by lazy { icon("PanelsTopLeft", "M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1 -2 2h-14a2 2 0 0 1 -2 -2v-14a2 2 0 0 1 2 -2Z", "M3 9h18", "M9 21V9") }
    val Maximize2 by lazy { icon("Maximize2", "M15 3h6v6", "m21 3-7 7", "m3 21 7-7", "M9 21H3v-6") }
    val Minimize2 by lazy { icon("Minimize2", "m14 10 7-7", "M20 10h-6V4", "m3 21 7-7", "M4 14h6v6") }
    val Plus by lazy { icon("Plus", "M5 12h14", "M12 5v14") }
    val Clock3 by lazy { icon("Clock3", "M2 12a10 10 0 1 0 20 0a10 10 0 1 0 -20 0Z", "M12 6v6h4") }
    val Hourglass by lazy { icon("Hourglass", "M5 22h14", "M5 2h14", "M17 22v-4.172a2 2 0 0 0 -.586 -1.414L12 12l-4.414 4.414A2 2 0 0 0 7 17.828V22", "M7 2v4.172a2 2 0 0 0 .586 1.414L12 12l4.414-4.414A2 2 0 0 0 17 6.172V2") }
    val Pause by lazy { icon("Pause", "M15 3h3a1 1 0 0 1 1 1v16a1 1 0 0 1 -1 1h-3a1 1 0 0 1 -1 -1v-16a1 1 0 0 1 1 -1Z", "M6 3h3a1 1 0 0 1 1 1v16a1 1 0 0 1 -1 1h-3a1 1 0 0 1 -1 -1v-16a1 1 0 0 1 1 -1Z") }
    val Play by lazy { icon("Play", "M5 5a2 2 0 0 1 3.008 -1.728l11.997 6.998a2 2 0 0 1 .003 3.458l-12 7A2 2 0 0 1 5 19z") }
    val Square by lazy { icon("Square", "M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1 -2 2h-14a2 2 0 0 1 -2 -2v-14a2 2 0 0 1 2 -2Z") }
    val SquareFilled by lazy { icon("SquareFilled", "M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1 -2 2h-14a2 2 0 0 1 -2 -2v-14a2 2 0 0 1 2 -2Z", filled = true) }
    val Mic by lazy { icon("Mic", "M12 19v3", "M19 10v2a7 7 0 0 1 -14 0v-2", "M12 2h0a3 3 0 0 1 3 3v7a3 3 0 0 1 -3 3h0a3 3 0 0 1 -3 -3v-7a3 3 0 0 1 3 -3Z") }
    val ArrowUp by lazy { icon("ArrowUp", "m5 12 7-7 7 7", "M12 19V5") }
    val ArrowDown by lazy { icon("ArrowDown", "M12 5v14", "m19 12-7 7-7-7") }
    val Zap by lazy { icon("Zap", "M15.914 4a1.5 1.5 0 0 0 -2.474 -1.561l-9 9A1.5 1.5 0 0 0 5.5 14h4.002a.5 .5 0 0 1 .471 .666L8.086 20a1.5 1.5 0 0 0 2.475 1.56l9-9A1.5 1.5 0 0 0 18.5 10h-3.997a.5 .5 0 0 1 -.472 -.667z") }
    val ChevronDown by lazy { icon("ChevronDown", "m6 9 6 6 6-6") }
    val ChevronUp by lazy { icon("ChevronUp", "m18 15-6-6-6 6") }
    val ChevronLeft by lazy { icon("ChevronLeft", "m15 18-6-6 6-6") }
    val ChevronRight by lazy { icon("ChevronRight", "m9 18 6-6-6-6") }
    val Search by lazy { icon("Search", "m21 21-4.34-4.34", "M3 11a8 8 0 1 0 16 0a8 8 0 1 0 -16 0Z") }
    val Settings by lazy { icon("Settings", "M9.671 4.136a2.34 2.34 0 0 1 4.659 0 2.34 2.34 0 0 0 3.319 1.915 2.34 2.34 0 0 1 2.33 4.033 2.34 2.34 0 0 0 0 3.831 2.34 2.34 0 0 1 -2.33 4.033 2.34 2.34 0 0 0 -3.319 1.915 2.34 2.34 0 0 1 -4.659 0 2.34 2.34 0 0 0 -3.32 -1.915 2.34 2.34 0 0 1 -2.33 -4.033 2.34 2.34 0 0 0 0 -3.831A2.34 2.34 0 0 1 6.35 6.051a2.34 2.34 0 0 0 3.319 -1.915", "M9 12a3 3 0 1 0 6 0a3 3 0 1 0 -6 0Z") }
    val Star by lazy { icon("Star", "M11.525 2.295a.53 .53 0 0 1 .95 0l2.31 4.679a2.123 2.123 0 0 0 1.595 1.16l5.166.756a.53 .53 0 0 1 .294 .904l-3.736 3.638a2.123 2.123 0 0 0 -.611 1.878l.882 5.14a.53 .53 0 0 1 -.771 .56l-4.618-2.428a2.122 2.122 0 0 0 -1.973 0L6.396 21.01a.53 .53 0 0 1 -.77 -.56l.881-5.139a2.122 2.122 0 0 0 -.611 -1.879L2.16 9.795a.53 .53 0 0 1 .294 -.906l5.165-.755a2.122 2.122 0 0 0 1.597 -1.16z") }
    val StarFilled by lazy { icon("StarFilled", "M11.525 2.295a.53 .53 0 0 1 .95 0l2.31 4.679a2.123 2.123 0 0 0 1.595 1.16l5.166.756a.53 .53 0 0 1 .294 .904l-3.736 3.638a2.123 2.123 0 0 0 -.611 1.878l.882 5.14a.53 .53 0 0 1 -.771 .56l-4.618-2.428a2.122 2.122 0 0 0 -1.973 0L6.396 21.01a.53 .53 0 0 1 -.77 -.56l.881-5.139a2.122 2.122 0 0 0 -.611 -1.879L2.16 9.795a.53 .53 0 0 1 .294 -.906l5.165-.755a2.122 2.122 0 0 0 1.597 -1.16z", filled = true) }
    val Camera by lazy { icon("Camera", "M13.997 4a2 2 0 0 1 1.76 1.05l.486.9A2 2 0 0 0 18.003 7H20a2 2 0 0 1 2 2v9a2 2 0 0 1 -2 2H4a2 2 0 0 1 -2 -2V9a2 2 0 0 1 2 -2h1.997a2 2 0 0 0 1.759 -1.048l.489-.904A2 2 0 0 1 10.004 4z", "M9 13a3 3 0 1 0 6 0a3 3 0 1 0 -6 0Z") }
    val Image by lazy { icon("Image", "M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1 -2 2h-14a2 2 0 0 1 -2 -2v-14a2 2 0 0 1 2 -2Z", "M7 9a2 2 0 1 0 4 0a2 2 0 1 0 -4 0Z", "m21 15-3.086-3.086a2 2 0 0 0 -2.828 0L6 21") }
    val FileText by lazy { icon("FileText", "M6 22a2 2 0 0 1 -2 -2V4a2 2 0 0 1 2 -2h8a2.4 2.4 0 0 1 1.704 .706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1 -2 2z", "M14 2v5a1 1 0 0 0 1 1h5", "M10 9H8", "M16 13H8", "M16 17H8") }
    val Files by lazy { icon("Files", "M15 2h-4a2 2 0 0 0 -2 2v11a2 2 0 0 0 2 2h8a2 2 0 0 0 2 -2V8", "M16.706 2.706A2.4 2.4 0 0 0 15 2v5a1 1 0 0 0 1 1h5a2.4 2.4 0 0 0 -.706 -1.706z", "M5 7a2 2 0 0 0 -2 2v11a2 2 0 0 0 2 2h8a2 2 0 0 0 1.732 -1") }
    val Sparkles by lazy { icon("Sparkles", "M11.017 2.814a1 1 0 0 1 1.966 0l1.051 5.558a2 2 0 0 0 1.594 1.594l5.558 1.051a1 1 0 0 1 0 1.966l-5.558 1.051a2 2 0 0 0 -1.594 1.594l-1.051 5.558a1 1 0 0 1 -1.966 0l-1.051-5.558a2 2 0 0 0 -1.594 -1.594l-5.558-1.051a1 1 0 0 1 0 -1.966l5.558-1.051a2 2 0 0 0 1.594 -1.594z", "M20 2v4", "M22 4h-4", "M2 20a2 2 0 1 0 4 0a2 2 0 1 0 -4 0Z") }
    val MessageCircle by lazy { icon("MessageCircle", "M2.992 16.342a2 2 0 0 1 .094 1.167l-1.065 3.29a1 1 0 0 0 1.236 1.168l3.413-.998a2 2 0 0 1 1.099 .092 10 10 0 1 0 -4.777 -4.719") }
    val ArrowDownToLine by lazy { icon("ArrowDownToLine", "M12 17V3", "m6 11 6 6 6-6", "M19 21H5") }
    val ArrowUpFromLine by lazy { icon("ArrowUpFromLine", "m18 9-6-6-6 6", "M12 3v14", "M5 21h14") }
    val Type by lazy { icon("Type", "M12 4v16", "M4 7V5a1 1 0 0 1 1 -1h14a1 1 0 0 1 1 1v2", "M9 20h6") }
    val Wrench by lazy { icon("Wrench", "M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.106-3.105c.32-.322.863-.22.983.218a6 6 0 0 1 -8.259 7.057l-7.91 7.91a1 1 0 0 1 -2.999 -3l7.91-7.91a6 6 0 0 1 7.057 -8.259c.438.12.54.662.219.984z") }
    val Brain by lazy { icon("Brain", "M12 18V5", "M15 13a4.17 4.17 0 0 1 -3 -4 4.17 4.17 0 0 1 -3 4", "M17.598 6.5A3 3 0 1 0 12 5a3 3 0 1 0 -5.598 1.5", "M17.997 5.125a4 4 0 0 1 2.526 5.77", "M18 18a4 4 0 0 0 2 -7.464", "M19.967 17.483A4 4 0 1 1 12 18a4 4 0 1 1 -7.967 -.517", "M6 18a4 4 0 0 1 -2 -7.464", "M6.003 5.125a4 4 0 0 0 -2.526 5.77") }
    val Layers by lazy { icon("Layers", "M12.83 2.18a2 2 0 0 0 -1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0 -1.83z", "M2 12a1 1 0 0 0 .58 .91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 12", "M2 17a1 1 0 0 0 .58 .91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 17") }
    val AudioLines by lazy { icon("AudioLines", "M2 10v3", "M6 6v11", "M10 3v18", "M14 8v7", "M18 5v13", "M22 10v3") }
    val Video by lazy { icon("Video", "m16 13 5.223 3.482a.5 .5 0 0 0 .777 -.416V7.87a.5 .5 0 0 0 -.752 -.432L16 10.5", "M4 6h10a2 2 0 0 1 2 2v8a2 2 0 0 1 -2 2h-10a2 2 0 0 1 -2 -2v-8a2 2 0 0 1 2 -2Z") }
    val Cpu by lazy { icon("Cpu", "M12 20v2", "M12 2v2", "M17 20v2", "M17 2v2", "M2 12h2", "M2 17h2", "M2 7h2", "M20 12h2", "M20 17h2", "M20 7h2", "M7 20v2", "M7 2v2", "M6 4h12a2 2 0 0 1 2 2v12a2 2 0 0 1 -2 2h-12a2 2 0 0 1 -2 -2v-12a2 2 0 0 1 2 -2Z", "M9 8h6a1 1 0 0 1 1 1v6a1 1 0 0 1 -1 1h-6a1 1 0 0 1 -1 -1v-6a1 1 0 0 1 1 -1Z") }
    val History by lazy { icon("History", "M3 12a9 9 0 1 0 9 -9 9.75 9.75 0 0 0 -6.74 2.74L3 8", "M3 3v5h5", "M12 7v5l4 2") }
    val Globe2 by lazy { icon("Globe2", "M21.54 15H17a2 2 0 0 0 -2 2v4.54", "M7 3.34V5a3 3 0 0 0 3 3a2 2 0 0 1 2 2c0 1.1.9 2 2 2a2 2 0 0 0 2 -2c0-1.1.9-2 2-2h3.17", "M11 21.95V18a2 2 0 0 0 -2 -2a2 2 0 0 1 -2 -2v-1a2 2 0 0 0 -2 -2H2.05", "M2 12a10 10 0 1 0 20 0a10 10 0 1 0 -20 0Z") }
    val ChartNoAxesCombined by lazy { icon("ChartNoAxesCombined", "M12 16v5", "M16 14v7", "M20 10v11", "m22 3 -8.646 8.646a.5 .5 0 0 1 -.708 0L9.354 8.354a.5 .5 0 0 0 -.707 0L2 15", "M4 18v3", "M8 14v7") }
    val ScanText by lazy { icon("ScanText", "M3 7V5a2 2 0 0 1 2 -2h2", "M17 3h2a2 2 0 0 1 2 2v2", "M21 17v2a2 2 0 0 1 -2 2h-2", "M7 21H5a2 2 0 0 1 -2 -2v-2", "M7 8h8", "M7 12h10", "M7 16h6") }
    val BookOpen by lazy { icon("BookOpen", "M12 7v14", "M3 18a1 1 0 0 1 -1 -1V4a1 1 0 0 1 1 -1h5a4 4 0 0 1 4 4 4 4 0 0 1 4 -4h5a1 1 0 0 1 1 1v13a1 1 0 0 1 -1 1h-6a3 3 0 0 0 -3 3 3 3 0 0 0 -3 -3z") }
    val Calendar by lazy { icon("Calendar", "M8 2v4", "M16 2v4", "M5 4h14a2 2 0 0 1 2 2v14a2 2 0 0 1 -2 2h-14a2 2 0 0 1 -2 -2v-14a2 2 0 0 1 2 -2Z", "M3 10h18") }
    val Clipboard by lazy { icon("Clipboard", "M9 2h6a1 1 0 0 1 1 1v2a1 1 0 0 1 -1 1h-6a1 1 0 0 1 -1 -1v-2a1 1 0 0 1 1 -1Z", "M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1 -2 2H6a2 2 0 0 1 -2 -2V6a2 2 0 0 1 2 -2h2") }
    val FolderOpen by lazy { icon("FolderOpen", "m6 14 1.5 -2.9A2 2 0 0 1 9.24 10H20a2 2 0 0 1 1.94 2.5l-1.54 6a2 2 0 0 1 -1.95 1.5H4a2 2 0 0 1 -2 -2V5a2 2 0 0 1 2 -2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H18a2 2 0 0 1 2 2v2") }
    val Smartphone by lazy { icon("Smartphone", "M7 2h10a2 2 0 0 1 2 2v16a2 2 0 0 1 -2 2h-10a2 2 0 0 1 -2 -2v-16a2 2 0 0 1 2 -2Z", "M12 18h.01") }
    val Volume2 by lazy { icon("Volume2", "M11 4.702a.705.705 0 0 0 -1.203 -.498L6.413 7.587A1.4 1.4 0 0 1 5.416 8H3a1 1 0 0 0 -1 1v6a1 1 0 0 0 1 1h2.416a1.4 1.4 0 0 1 .997.413l3.383 3.384A.705.705 0 0 0 11 19.298z", "M16 9a5 5 0 0 1 0 6", "M19.364 18.364a9 9 0 0 0 0 -12.728") }
    val Database by lazy { icon("Database", "M3 5a9 3 0 1 0 18 0a9 3 0 1 0 -18 0Z", "M3 5V19A9 3 0 0 0 21 19V5", "M3 12A9 3 0 0 0 21 12") }
    val Plug by lazy { icon("Plug", "M12 22v-5", "M9 8V2", "M15 8V2", "M18 8v5a4 4 0 0 1 -4 4h-4a4 4 0 0 1 -4 -4V8Z") }
    val MessageCircleQuestion by lazy { icon("MessageCircleQuestion", "M7.9 20A9 9 0 1 0 4 16.1L2 22Z", "M9.09 9a3 3 0 0 1 5.83 1c0 2 -3 3 -3 3", "M12 17h.01") }
    val CircleCheck by lazy { icon("CircleCheck", "M2 12a10 10 0 1 0 20 0a10 10 0 1 0 -20 0Z", "m9 12 2 2 4 -4") }
    val Terminal by lazy { icon("Terminal", "M4 17L10 11 4 5", "M12 19L20 19") }
    val Bookmark by lazy { icon("Bookmark", "m19 21 -7 -4 -7 4V5a2 2 0 0 1 2 -2h10a2 2 0 0 1 2 2v16z") }
}
