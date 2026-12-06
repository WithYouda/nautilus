package com.nautilus.compose.room

import android.graphics.RenderEffect
import android.graphics.RuntimeShader
import android.os.Build
import androidx.annotation.RequiresApi
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asComposeRenderEffect
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.unit.Dp

// The runtime effect's input is the Haze layer alone. Near-edge normals pull the
// sampled backdrop inward; at and beyond the 16dp bevel the sampling offset is zero.
private const val meniscusShader = """
uniform shader backdrop;
uniform float2 bounds;
uniform float radius;
uniform float bevel;
uniform float displacement;
uniform float saturation;
uniform float brightness;
half4 main(float2 xy) {
    float2 p = xy - bounds * 0.5;
    float2 q = abs(p) - (bounds * 0.5 - radius);
    float2 outside = max(q, float2(0));
    float d = length(outside) + min(max(q.x, q.y), 0.0) - radius;
    float t = clamp(1.0 + d / bevel, 0.0, 1.0);
    float2 normal = length(outside) > 0.0 ? outside / max(length(outside), 0.0001)
                       : (q.x > q.y ? float2(1,0) : float2(0,1));
    float2 delta = -sign(p) * normal * sin(t * 1.5707963) * t * displacement;
    half4 color = backdrop.eval(clamp(xy + delta, float2(0.5), bounds - 0.5));
    half luminance = dot(color.rgb, half3(0.2126, 0.7152, 0.0722));
    return half4(clamp(mix(half3(luminance), color.rgb, saturation) * brightness, 0.0, color.a), color.a);
}
"""

@RequiresApi(Build.VERSION_CODES.TIRAMISU)
@Composable internal fun Modifier.refractComposerBackdrop(radius: Dp, night: Boolean): Modifier {
    val shader = remember { runCatching { RuntimeShader(meniscusShader) }.getOrNull() } ?: return this
    return graphicsLayer {
        if (size.width >= 1f && size.height >= 1f) {
            shader.setFloatUniform("bounds", size.width, size.height)
            shader.setFloatUniform("radius", radius.toPx().coerceAtMost(size.height / 2f))
            shader.setFloatUniform("bevel", 16f * density)
            // SVG scale=16, with +/-124 in the 8-bit displacement channels.
            shader.setFloatUniform("displacement", 16f * density * 124f / 255f)
            shader.setFloatUniform("saturation", if (night) 1.7f else 1.8f)
            shader.setFloatUniform("brightness", if (night) 1.10f else 1.03f)
            renderEffect = RenderEffect.createRuntimeShaderEffect(shader, "backdrop").asComposeRenderEffect()
        }
    }
}

// AGSL translation of the approved three-mode fluid warp. The runtime shader returns premultiplied color.
internal const val composerFluidShader = """
uniform float2 bounds;
uniform float saturation;

uniform float uTime;
uniform float uDark;
uniform float uMode;

float2 rotateDomain(float2 p, float a) {
  float s = sin(a);
  float c = cos(a);
  return float2(p.x*c - p.y*s, p.x*s + p.y*c);
}

// Smooth organic Apple Music fluid domain warp (no linear bounce!)
float2 fluidWarp(float2 p, float t) {
  float2 q = p;
  if (uMode < 0.5) {
    // Mode 0: Swirl Mesh (Apple Music Lyrics signature vortex fold)
    q = rotateDomain(q, t * 0.14);
    q += 0.34 * float2(sin(q.y * 2.4 + t * 0.85), cos(q.x * 2.1 - t * 0.72));
    q += 0.24 * float2(cos(q.y * 3.7 - t * 0.62 + q.x * 1.3), sin(q.x * 3.2 + t * 0.91 - q.y * 1.1));
    q += 0.12 * float2(sin(q.x * 5.0 + q.y * 2.5 - t * 1.1), cos(q.y * 4.6 - t * 0.8));
  } else if (uMode < 1.5) {
    // Mode 1: Silk Tide (Horizontal sweeping silk ribbons along capsule)
    q.x -= t * 0.28;
    q.y += 0.36 * sin(q.x * 2.8 + t * 0.95);
    q.x += 0.28 * cos(q.y * 3.1 - t * 0.78);
    q += 0.18 * float2(sin(q.y * 4.2 + t * 1.15), cos(q.x * 3.6 - t * 0.88));
  } else {
    // Mode 2: Aurora Drift (Dreamy slow deep-sea caustic breath)
    q = rotateDomain(q, sin(t * 0.18) * 0.35);
    q += 0.40 * float2(sin(q.y * 1.9 + t * 0.52), cos(q.x * 1.7 + t * 0.44));
    q += 0.22 * float2(cos(q.x * 3.0 - q.y * 2.2 - t * 0.66), sin(q.y * 2.8 + t * 0.58));
  }
  return q;
}

half4 main(float2 xy) {
  // Aspect-corrected coordinates centered in capsule
  float2 uv = float2(xy.x / bounds.x, 1.0 - xy.y / bounds.y);
  float2 p = (uv - 0.5) * float2(2.8, 1.15);
  float t = uTime;

  float2 w1 = fluidWarp(p, t);
  float2 w2 = fluidWarp(p * 1.15 + float2(0.7, -0.4), t * 0.82 + 2.1);

  // 4 continuously orbiting chromatic fluid pools (Nautilus sapphire, cyan, iris-violet, coral-rose)
  float2 cBlue   = float2(cos(t * 0.53) * 1.05, sin(t * 0.67) * 0.48);
  float2 cCoral  = float2(cos(t * 0.47 + 2.4) * 1.08, sin(t * 0.59 + 1.1) * 0.46);
  float2 cIris   = float2(sin(t * 0.41 + 4.1) * 0.92, cos(t * 0.53 + 2.8) * 0.44);
  float2 cPearl  = float2(cos(t * 0.61 + 5.2) * 0.95, sin(t * 0.49 + 3.9) * 0.42);

  float fBlue  = exp(-1.15 * length(w1 - cBlue));
  float fCoral = exp(-1.12 * length(w2 - cCoral));
  float fIris  = exp(-1.25 * length(w1 * 0.9 - cIris));
  float fPearl = exp(-1.45 * length(w2 * 0.85 - cPearl));

  // Soft caustic silk wave modulation
  float silk = 0.5 + 0.5 * sin(w1.x * 2.6 + w2.y * 2.2 - t * 0.9);
  fBlue  *= (0.78 + 0.34 * silk);
  fCoral *= (0.78 + 0.34 * (1.0 - silk));

  float3 colBlue  = mix(float3(0.28, 0.66, 0.99), float3(0.35, 0.72, 1.00), uDark);
  float3 colCoral = mix(float3(0.98, 0.48, 0.42), float3(1.00, 0.52, 0.44), uDark);
  float3 colIris  = mix(float3(0.62, 0.54, 0.96), float3(0.68, 0.58, 0.98), uDark);
  float3 colPearl = mix(float3(1.00, 0.99, 0.97), float3(0.76, 0.90, 1.00), uDark);

  float sum = fBlue + fCoral + fIris + fPearl + 0.25;
  float3 rgb = (colBlue * fBlue + colCoral * fCoral + colIris * fIris + colPearl * fPearl) / sum;

  // Keep center slightly more translucent for crystal text clarity, gently richer toward curved edges
  float edgeBoost = smoothstep(0.10, 0.95, length((uv - 0.5) * float2(1.45, 1.85)));
  float alpha = mix(0.36, 0.72, edgeBoost) * clamp(sum * 0.62, 0.28, 0.92);
  float lum = dot(rgb, float3(0.2126, 0.7152, 0.0722));
  rgb = clamp(mix(float3(lum), rgb, saturation), 0.0, 1.0);
  return half4(rgb * alpha, alpha);
}
"""
