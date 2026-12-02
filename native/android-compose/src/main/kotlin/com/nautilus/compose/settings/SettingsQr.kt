package com.nautilus.compose.settings

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import com.nautilus.compose.ports.PickedFile
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlin.math.*

/** Decode an exported QR image without requesting camera access or sending the image elsewhere. */
internal suspend fun decodeSettingsQrImage(file: PickedFile): String? = withContext(Dispatchers.IO) {
    val options = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    file.openStream().use { BitmapFactory.decodeStream(it, null, options) }
    if (min(options.outWidth, options.outHeight) <= 0) return@withContext null
    options.inJustDecodeBounds = false
    while (max(options.outWidth, options.outHeight) / options.inSampleSize.coerceAtLeast(1) > 2048)
        options.inSampleSize = options.inSampleSize.coerceAtLeast(1) * 2
    val bitmap = file.openStream().use { BitmapFactory.decodeStream(it, null, options) } ?: return@withContext null
    try {
        val w = bitmap.width
        val h = bitmap.height
        val pixels = IntArray(w*h)
        bitmap.getPixels(pixels,0,w,0,0,w,h)
        val dark = BooleanArray(pixels.size) {
            val p = pixels[it]
            (p ushr 24) > 127 && ((p shr 16 and 255)*3 + (p shr 8 and 255)*6 + (p and 255)) < 1280
        }
        decodeSettingsQrPixels(w,h,dark)
    } finally { bitmap.recycle() }
}

private data class Finder(val x:Double,val y:Double,val pitch:Double,var lines:Int = 1)
private fun finderPitch(runs:IntArray):Double {
    val pitch = runs.sum()/7.0
    if(pitch < .9 || runs.indices.any { i ->
        val units = if(i==2) 3 else 1
        abs(runs[i]-units*pitch) > units*pitch*.55
    }) return 0.0
    return pitch
}

internal fun decodeSettingsQrPixels(w:Int,h:Int,dark:BooleanArray):String? {
    val candidates = mutableListOf<Finder>()
    for (y in 0 until h step max(1,h/900)) {
        val runs = IntArray(5)
        var black = false
        for (x in 0..w) {
            val color = x<w && dark[y*w+x]
            if (color == black) { runs[4]++; continue }
            if (black) {
                val pitch = finderPitch(runs)
                if (pitch > 0) {
                    val cx = (x-runs[4]-runs[3]-runs[2]/2).coerceIn(0,w-1)
                    var top = y
                    var bottom = y+1
                    while(top>0 && dark[(top-1)*w+cx]) top--
                    while(bottom<h && dark[bottom*w+cx]) bottom++
                    val center = (top+bottom-1)*.5
                    val vert = IntArray(5)
                    vert[2] = bottom-top
                    while(top>0 && !dark[(top-1)*w+cx]) { top--; vert[1]++ }
                    while(top>0 && dark[(top-1)*w+cx]) { top--; vert[0]++ }
                    while(bottom<h && !dark[bottom*w+cx]) { bottom++; vert[3]++ }
                    while(bottom<h && dark[bottom*w+cx]) { bottom++; vert[4]++ }
                    val dy = finderPitch(vert)
                    if (dy in pitch*.75..pitch*1.33) {
                        val existing = candidates.find { abs(it.x-cx)<pitch*2 && abs(it.y-center)<dy*2 }
                        if(existing!=null) existing.lines++
                        else if(candidates.size<256) candidates += Finder(cx.toDouble(),center,(pitch+dy)/2)
                    }
                }
            }
            for (i in 0..3) runs[i]=runs[i+1]
            runs[4]=1
            black=color
        }
    }
    val best=candidates.sortedByDescending { it.lines }.take(18)
    for (a in best) for (b in best) for (c in best) {
        val bx=b.x-a.x; val by=b.y-a.y; val cx=c.x-a.x; val cy=c.y-a.y
        val width=hypot(bx,by); val height=hypot(cx,cy)
        if (width < a.pitch*12 || height !in width*.82..width*1.22 ||
            bx*cy-by*cx <= 0 || abs(bx*cx+by*cy) > width*height*.12) continue
        val meanPitch = (a.pitch+b.pitch+c.pitch)/3
        val estimate = (((width+height)/2/meanPitch+7-17)/4).roundToInt()
        for (v in listOf(estimate,estimate-1,estimate+1)) {
            if(v !in 1..40) continue
            val n=17+4*v
            val modules=BooleanArray(n*n)
            for(y in 0 until n) for(x in 0 until n) {
                val u=(x-3.0)/(n-7); val t=(y-3.0)/(n-7)
                val sx=(a.x+bx*u+cx*t).roundToInt().coerceIn(0,w-1)
                val sy=(a.y+by*u+cy*t).roundToInt().coerceIn(0,h-1)
                modules[y*n+x]=dark[sy*w+sx]
            }
            readQrModules(modules,v)?.let { return it }
        }
    }
    return null
}

// QR Code Model 2 format information carries the ECC level and data mask (BCH 15,5).
private fun qrFormat(payload:Int):Int {
    var rem=payload
    repeat(10){ rem=(rem shl 1) xor (if(rem and 0x200 != 0) 0x537 else 0) }
    return ((payload shl 10) or rem) xor 0x5412
}
private fun qrMask(mask:Int,x:Int,y:Int):Boolean = when(mask) {
    0 -> (x+y)%2==0
    1 -> y%2==0
    2 -> x%3==0
    3 -> (x+y)%3==0
    4 -> (y/2+x/3)%2==0
    5 -> (x*y)%2+(x*y)%3==0
    6 -> ((x*y)%2+(x*y)%3)%2==0
    else -> ((x+y)%2+(x*y)%3)%2==0
}

private class QrGrid(val v:Int) {
    val n=17+4*v
    val cells=BooleanArray(n*n)
    private val fixed=BooleanArray(n*n)
    fun put(x:Int,y:Int,value:Boolean) {
        if(x in 0 until n && y in 0 until n) { fixed[y*n+x]=true; cells[y*n+x]=value }
    }
    fun format(bits:Int) {
        fun bit(i:Int)=bits and (1 shl i)!=0
        for (i in 0..5) put(8,i,bit(i))
        put(8,7,bit(6)); put(8,8,bit(7)); put(7,8,bit(8))
        for(i in 9..14) put(14-i,8,bit(i))
        for(i in 0..7) put(n-1-i,8,bit(i))
        for(i in 8..14) put(8,n-15+i,bit(i))
        put(8,n-8,true)
    }
    init {
        for(i in 0 until n){put(6,i,i%2==0);put(i,6,i%2==0)}
        for ((x,y) in listOf(3 to 3,n-4 to 3,3 to n-4)) for(j in -4..4) for(i in -4..4)
            put(x+i,y+j,max(abs(i),abs(j)) !in listOf(2,4))
        if(v>1) {
            val count=v/7+2
            val step = if(v==32) 26 else (v*4+count*2+1)/(count*2-2)*2
            val pos=IntArray(count){ if(it==0) 6 else n-7-(count-1-it)*step }
            for(i in pos.indices) for(j in pos.indices) {
                if((i==0 && (j==0 || j==count-1)) || (i==count-1 && j==0)) continue
                for(dy in -2..2) for(dx in -2..2) put(pos[i]+dx,pos[j]+dy,max(abs(dx),abs(dy))!=1)
            }
        }
        format(0)
        if(v>=7){
            var rem=v
            repeat(12){rem=(rem shl 1) xor (if(rem and 2048!=0) 0x1f25 else 0)}
            val bits=v shl 12 or rem
            for(i in 0..17){val a=n-11+i%3;val b=i/3; val bit=bits and (1 shl i)!=0;put(a,b,bit);put(b,a,bit)}
        }
    }
    fun traverse(visit:(index:Int,x:Int,y:Int)->Unit):Int {
        var right=n-1
        var index=0
        while(right>=1) {
            if(right==6) right--
            for(row in 0 until n) {
                val y=if((right+1) and 2==0) n-1-row else row
                for(x in right downTo right-1) if(!fixed[y*n+x]) visit(index++,x,y)
            }
            right-=2
        }
        return index
    }
}

private fun readQrModules(cells:BooleanArray,v:Int):String? {
    val grid=QrGrid(v)
    val n=grid.n
    fun bit(x:Int,y:Int) = if(cells[y*n+x]) 1 else 0
    var fmt=0
    for(i in 0..5) fmt=fmt or (bit(8,i) shl i)
    fmt=fmt or (bit(8,7) shl 6) or (bit(8,8) shl 7) or (bit(7,8) shl 8)
    for(i in 9..14) fmt=fmt or (bit(14-i,8) shl i)
    val code=(0..31).minBy { Integer.bitCount(qrFormat(it) xor fmt) }
    if(Integer.bitCount(qrFormat(code) xor fmt)>3) return null
    val level=intArrayOf(1,0,3,2)[code/8]
    val raw=IntArray(n*n/8+1)
    val total=grid.traverse { i,x,y ->
        if(cells[y*n+x] xor qrMask(code%8,x,y)) raw[i/8]=raw[i/8] or (128 shr (i%8))
    }/8
    val count=qrBlocks[level][v]
    val ecc=qrEcc[level][v]
    val blocks=Array(count){IntArray(total/count-ecc+if(it>=count-total%count) 1 else 0)}
    var at=0
    for(j in 0 until blocks.last().size) for(block in blocks) if(j<block.size) block[j]=raw[at++]
    val divis=divisor(ecc)
    val parity=blocks.map { remainder(it,divis) }
    for(i in 0 until ecc) for(p in parity) if(p[i]!=raw[at++]) return null
    val bytes=blocks.flatMap { it.asList() }
    var pos=0
    fun bits(k:Int):Int {
        if(pos+k>bytes.size*8) throw IndexOutOfBoundsException()
        var result=0
        repeat(k){ result=result*2+(bytes[pos/8] shr (7-pos%8) and 1); pos++ }
        return result
    }
    val letters="0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ $%*+-./:"
    val group=if(v<10) 0 else if(v<27) 1 else 2
    return try {
        buildString {
            while(pos+4<=bytes.size*8) {
                when(bits(4)) {
                    0 -> break
                    1 -> {
                        var length=bits(intArrayOf(10,12,14)[group])
                        while(length>0){val chunk=min(3,length); val s=bits(intArrayOf(0,4,7,10)[chunk]).toString()
                            if(s.length>chunk) return null
                            append(s.padStart(chunk,'0')); length-=chunk }
                    }
                    2 -> {
                        var length=bits(intArrayOf(9,11,13)[group])
                        while(length>=2){val pair=bits(11);append(letters[pair/45]);append(letters[pair%45]);length-=2}
                        if(length==1) append(letters[bits(6)])
                    }
                    4 -> append(ByteArray(bits(if(v<10) 8 else 16)){bits(8).toByte()}.toString(Charsets.UTF_8))
                    7 -> if(bits(8) !in listOf(3,26)) return null
                    else -> return null
                }
            }
        }.takeIf { it.isNotBlank() }
    } catch (_:IndexOutOfBoundsException){null}
}

private fun gf(a:Int,b:Int):Int {
    var n=a; var m=b; var out=0
    while(m!=0){if(m and 1!=0) out=out xor n; n=(n shl 1) xor (if(n>=128) 0x11d else 0);m=m ushr 1}
    return out
}
private fun divisor(degree:Int):IntArray {
    val p=IntArray(degree); p[degree-1]=1
    var root=1
    repeat(degree){ for(i in p.indices) p[i]=gf(p[i],root) xor p.getOrElse(i+1){0};root=gf(root,2) }
    return p
}
private fun remainder(data:IntArray,poly:IntArray):IntArray {
    val r=IntArray(poly.size)
    for(b in data){val lead=b xor r[0];for(i in r.indices) r[i]=r.getOrElse(i+1){0} xor gf(poly[i],lead)}
    return r
}

// Standard QR Model 2 table values, in L/M/Q/H order.
private val qrEcc = arrayOf(
    intArrayOf(-1, 7, 10, 15, 20, 26, 18, 20, 24, 30, 18, 20, 24, 26, 30, 22, 24, 28, 30, 28, 28, 28, 28, 30, 30, 26, 28, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30),
    intArrayOf(-1, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26, 30, 22, 22, 24, 24, 28, 28, 26, 26, 26, 26, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28),
    intArrayOf(-1, 13, 22, 18, 26, 18, 24, 18, 22, 20, 24, 28, 26, 24, 20, 30, 24, 28, 28, 26, 30, 28, 30, 30, 30, 30, 28, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30),
    intArrayOf(-1, 17, 28, 22, 16, 22, 28, 26, 26, 24, 28, 24, 28, 22, 24, 24, 30, 28, 28, 26, 28, 30, 24, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30),
)
private val qrBlocks = arrayOf(
    intArrayOf(-1, 1, 1, 1, 1, 1, 2, 2, 2, 2, 4, 4, 4, 4, 4, 6, 6, 6, 6, 7, 8, 8, 9, 9, 10, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 19, 20, 21, 22, 24, 25),
    intArrayOf(-1, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5, 5, 8, 9, 9, 10, 10, 11, 13, 14, 16, 17, 17, 18, 20, 21, 23, 25, 26, 28, 29, 31, 33, 35, 37, 38, 40, 43, 45, 47, 49),
    intArrayOf(-1, 1, 1, 2, 2, 4, 4, 6, 6, 8, 8, 8, 10, 12, 16, 12, 17, 16, 18, 21, 20, 23, 23, 25, 27, 29, 34, 34, 35, 38, 40, 43, 45, 48, 51, 53, 56, 59, 62, 65, 68),
    intArrayOf(-1, 1, 1, 2, 4, 4, 4, 5, 6, 8, 8, 11, 11, 16, 16, 18, 16, 19, 21, 25, 25, 25, 34, 30, 32, 35, 37, 40, 42, 45, 48, 51, 54, 57, 60, 63, 66, 70, 74, 77, 81),
)

internal fun pairingQrGrid(text:String):Pair<Int,BooleanArray>? {
    val message=text.toByteArray(Charsets.UTF_8)
    // Medium correction, byte mode. Compute capacity before allocating the matrix.
    fun total(v:Int):Int {
        var bits=(16*v+128)*v+64
        if(v>=2){val k=v/7+2;bits-=(25*k-10)*k-55}
        if(v>=7) bits-=36
        return bits/8
    }
    fun capacity(v:Int)=total(v)-qrBlocks[1][v]*qrEcc[1][v]
    val version=(1..40).firstOrNull { 4+(if(it<10) 8 else 16)+message.size*8<=capacity(it)*8 } ?: return null
    val grid=QrGrid(version)
    val data=IntArray(capacity(version))
    var cursor=0
    fun write(value:Int,length:Int) {
        for(i in length-1 downTo 0) {
            if(value and (1 shl i)!=0) data[cursor/8]=data[cursor/8] or (128 shr (cursor%8))
            cursor++
        }
    }
    write(4,4); write(message.size,if(version<10) 8 else 16)
    message.forEach { write(it.toInt() and 255,8) }
    cursor+=min(4,data.size*8-cursor)
    val firstPad=(cursor+7)/8
    for(i in firstPad until data.size) data[i]=if((i-firstPad)%2==0) 236 else 17
    val count=qrBlocks[1][version];val ecc=qrEcc[1][version]
    var offset=0
    val blocks=Array(count){ i ->
        val length=data.size/count+if(i>=count-data.size%count) 1 else 0
        data.copyOfRange(offset,offset+length).also { offset+=length }
    }
    val poly=divisor(ecc); val parity=blocks.map { remainder(it,poly) }
    val raw=IntArray(total(version)); var index=0
    for(i in blocks.last().indices) for(b in blocks) if(i<b.size) raw[index++]=b[i]
    for(i in 0 until ecc) for(b in parity) raw[index++]=b[i]
    grid.format(qrFormat(0))
    grid.traverse { i,x,y ->
        val value=i/8<raw.size && raw[i/8] and (128 shr (i%8))!=0
        grid.cells[y*grid.n+x]=value xor qrMask(0,x,y)
    }
    return grid.n to grid.cells
}

internal suspend fun pairingQrBitmap(code:String):Bitmap? = withContext(Dispatchers.Default) {
    val (n,grid)=pairingQrGrid(code) ?: return@withContext null
    val size=n+8
    val pixels=IntArray(size*size){ android.graphics.Color.WHITE }
    for(y in 0 until n) for(x in 0 until n) if(grid[y*n+x]) pixels[(y+4)*size+x+4]=android.graphics.Color.BLACK
    val original=Bitmap.createBitmap(pixels,size,size,Bitmap.Config.ARGB_8888)
    Bitmap.createScaledBitmap(original,size*4,size*4,false).also { original.recycle() }
}
