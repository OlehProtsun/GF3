import type { HeroThemeMaterial } from "../model/heroThemes";

export type HeroFluidSource = {
  material?: HeroThemeMaterial;
  legacyTexture?: number;
  src?: string;
  focus: [number, number];
  tint: number;
  tone: "light" | "dark";
  center: [number, number, number];
  edge: [number, number, number];
  accent: [number, number, number];
  detail: [number, number, number];
};

const vertexSource = `
attribute vec2 point;
varying vec2 viewUV;
void main() {
  gl_Position = vec4(point, 0.0, 1.0);
  viewUV = vec2(point.x * .5 + .5, .5 - point.y * .5);
}`;

// The cross-coupled waves approximate a circulating, spatially varying flow.
// Separate locations have different directions/velocities, with restrained
// motion at the edges: the fixed canvas contains no whole-image pan.
const fragmentSource = `
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif
varying vec2 viewUV;
uniform sampler2D plate;
uniform vec3 center, edge, accent, detail;
uniform vec4 motion, relief;
uniform vec2 crop, anchor;
uniform float phase, material, photo, tint, dark;

vec2 liquidUV(vec2 p) {
  vec2 q = p * motion.xy;
  float a = q.x + .73*q.y + phase * 7.0;
  float b = 1.36*q.y - .37*q.x - phase * 9.0;
  float c = q.y - 1.24*q.x;
  vec2 stream = vec2(
    sin(b) * cos(a) + .32*sin(c * 1.8 + q.x + phase * 19.0),
    -sin(a) * cos(b) + .34*cos(c * 2.0 - q.y + phase * 22.0)
  );
  float feather = .22 + .78*sin(p.x*3.141593)*sin(p.y*3.141593);
  return clamp(p + stream * motion.zw * feather, 0.015, 0.985);
}

float pool(vec2 p, vec2 at, vec2 radii) {
  return 1.0 - smoothstep(.08, 1.38, length((p - at) / radii));
}

void main() {
  vec2 p = liquidUV(viewUV);
  if (photo > .5) {
    vec2 sampleUV = (1.0 - crop) * anchor + p * crop;
    vec3 surface = texture2D(plate, sampleUV).rgb;
    float luma = dot(surface, vec3(.2126, .7152, .0722));
    vec3 dyed = clamp(vec3(luma) + (accent - vec3(dot(accent, vec3(.2126, .7152, .0722)))) * .82, 0.0, 1.0);
    surface = mix(surface, dyed, tint);
    float ridge = pow(.5 + .5*sin((p.x + .68*p.y) * 13.0 + phase * 8.0), 6.0);
    if (material < 1.5) {
      // A restrained chromatic fringe accents the moving glass folds.
      float fringe = (texture2D(plate, sampleUV + vec2(.0035 * ridge, 0.0)).r - surface.r);
      surface.r += fringe * .22;
      surface += detail * ridge * .045;
    } else if (material < 2.5) {
      // Glow follows the actual bright molten channels, not a screen overlay.
      surface += accent * pow(luma, 2.0) * (.05 + .13 * ridge);
    } else if (material < 3.5) {
      surface = mix(surface, detail, .12 * ridge * smoothstep(.36, .86, luma));
    } else if (material < 4.5) {
      surface = mix(surface, accent, .11 * ridge * (1.0 - luma));
    } else {
      surface = mix(surface, detail, .055 * ridge);
    }
    gl_FragColor = vec4(clamp(surface, 0.0, 1.0), .96);
  } else {
    // A broad dyed base and two reflected faces of the same curving relief.
    // Keep an atlas texture visible underneath (linen, subtle grain, etc.).
    vec2 q = p - vec2(.5, .52);
    vec2 along = vec2(dot(q, relief.xy), dot(q, vec2(-relief.y, relief.x)));
    float curl = sin(along.y*5.4 - phase*7.0) * .97 + 2.4*along.y*along.y;
    float fold = along.x * relief.z + curl + phase*6.0;
    float height = cos(fold);
    float slope = sin(fold);
    float broad = .5 + .5 * (.74*height + .67*slope);
    float shade = smoothstep(.29, .95, .5 - .5*(.52*height + .85*slope));
    float crest = smoothstep(.71, .997, .5 + .5 * (.98*height + .18*slope));

    float spread = smoothstep(.03, 1.02, .61*p.x + .33*p.y + .12*height);
    vec3 pigment = mix(center, edge, spread*.77);
    vec2 tintCenter = vec2(.66 + .11*sin(phase*8.0), .58 + .17*cos(phase*7.0));
    vec2 softbox = vec2(.42 + .18*cos(phase*9.0), .29 + .16*sin(phase*8.0));
    pigment = mix(pigment, accent, pool(p, tintCenter, vec2(.65,.58))*.73);
    vec3 darkFace = mix(center, edge, .85) * mix(.79, .57, dark);
    vec3 lightFace = mix(mix(center, accent, .45), detail, .55);
    vec3 specular = mix(detail, vec3(1.0), mix(.56, .26, dark));
    float bounce = pool(p, softbox, vec2(.57,.55));
    float gloss = relief.w;
    pigment = mix(pigment, darkFace, shade*(.38 + .20*gloss));
    pigment = mix(pigment, lightFace, broad*(.24 + .16*bounce));
    pigment = mix(pigment, specular, crest*(.13 + .47*bounce)*gloss);
    gl_FragColor = vec4(pigment, .82);
  }
}`;

const settings: Record<HeroThemeMaterial | "legacy", readonly [number, number, number, number, number]> = {
  legacy:   [5.7, 6.1, .104, .093, 0],
  glass:    [6.8, 7.3, .069, .050, 1],
  lava:     [5.4, 6.5, .080, .098, 2],
  mercury:  [4.8, 6.1, .088, .078, 3],
  ink:      [7.6, 6.7, .093, .068, 4],
  gradient: [3.7, 5.2, .087, .069, 5],
};

// The existing atlas texture IDs are locale-independent. Matte textiles
// get broad low-gloss folds; silk, pearl and prism get narrower reflective crests.
const legacyRelief: readonly (readonly [angle: number, frequency: number, gloss: number])[] = [
  [-26, 13.0, .66], // smooth
  [-31, 14.5, .87], // silk
  [52, 8.6, .35], // linen
  [-40, 15.3, .92], // prism
  [24, 7.6, .24], // mist
  [17, 15.1, .90], // mother of pearl
  [-17, 11.6, .63], // frosted glass
  [30, 15.8, .70], // waves
  [-36, 8.1, .46], // soft halo
  [69, 13.7, .60], // rain glass
  [41, 12.7, .84], // arc of light
  [-48, 16.7, .68], // marble
  [-23, 8.5, .39], // velvet
  [-29, 15.5, .94], // satin
  [36, 10.1, .48], // ink layers
  [55, 8.1, .31], // fine grain
];

function compile(gl: WebGLRenderingContext, type: number, source: string) {
  const shader = gl.createShader(type);
  if (!shader) return null;
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (gl.getShaderParameter(shader, gl.COMPILE_STATUS)) return shader;
  gl.deleteShader(shader);
  return null;
}

export function createHeroFluidRenderer(canvas: HTMLCanvasElement) {
  const gl = canvas.getContext("webgl", {
    alpha: true, antialias: false, depth: false, stencil: false,
    premultipliedAlpha: false, preserveDrawingBuffer: false, powerPreference: "low-power",
  });
  if (!gl) return null;
  const vertex = compile(gl, gl.VERTEX_SHADER, vertexSource);
  const fragment = compile(gl, gl.FRAGMENT_SHADER, fragmentSource);
  const program = gl.createProgram();
  if (program && vertex && fragment) {
    gl.attachShader(program, vertex);
    gl.attachShader(program, fragment);
    gl.linkProgram(program);
    gl.detachShader(program, vertex);
    gl.detachShader(program, fragment);
  }
  if (vertex) gl.deleteShader(vertex);
  if (fragment) gl.deleteShader(fragment);
  if (!program || !vertex || !fragment || !gl.getProgramParameter(program, gl.LINK_STATUS)) {
    if (program) gl.deleteProgram(program);
    return null;
  }
  const quad = gl.createBuffer();
  const bitmap = gl.createTexture();
  if (!quad || !bitmap) {
    if (quad) gl.deleteBuffer(quad);
    if (bitmap) gl.deleteTexture(bitmap);
    gl.deleteProgram(program);
    return null;
  }
  const names = ["phase", "plate", "center", "edge", "accent", "detail", "motion", "relief", "crop", "anchor", "material", "photo", "tint", "dark"] as const;
  const u = Object.fromEntries(names.map(name => [name, gl.getUniformLocation(program, name)])) as Record<typeof names[number], WebGLUniformLocation | null>;
  gl.useProgram(program);
  gl.bindBuffer(gl.ARRAY_BUFFER, quad);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
  const point = gl.getAttribLocation(program, "point");
  gl.enableVertexAttribArray(point);
  gl.vertexAttribPointer(point, 2, gl.FLOAT, false, 0, 0);
  gl.activeTexture(gl.TEXTURE0);
  gl.bindTexture(gl.TEXTURE_2D, bitmap);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
  gl.uniform1i(u.plate, 0);
  // Samplers must be complete, even in the procedural gradient branch.
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array([0, 0, 0, 255]));
  let imageAspect = 1;
  let previousImage: HTMLImageElement | null = null;

  return {
    apply(source: HeroFluidSource, image: HTMLImageElement | null) {
      if (image && image !== previousImage) {
        try {
          gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, image);
          if (gl.getError() !== gl.NO_ERROR) return false;
        } catch { return false; }
        imageAspect = image.naturalWidth / image.naturalHeight;
        previousImage = image;
      }
      const [x, y, dx, dy, mode] = settings[source.material ?? "legacy"];
      gl.uniform4f(u.motion, x, y, dx, dy);
      const [degrees, frequency, gloss] = legacyRelief[source.legacyTexture ?? 0] ?? legacyRelief[0];
      const angle = degrees * Math.PI / 180;
      gl.uniform4f(u.relief, Math.cos(angle), Math.sin(angle), frequency, gloss);
      gl.uniform1f(u.material, mode);
      gl.uniform1f(u.photo, Number(Boolean(image)));
      gl.uniform1f(u.tint, source.tint);
      gl.uniform1f(u.dark, Number(source.tone === "dark"));
      gl.uniform2f(u.anchor, ...source.focus);
      gl.uniform3f(u.center, ...source.center);
      gl.uniform3f(u.edge, ...source.edge);
      gl.uniform3f(u.accent, ...source.accent);
      gl.uniform3f(u.detail, ...source.detail);
      return true;
    },
    resize(width: number, height: number) {
      if (canvas.width !== width) canvas.width = width;
      if (canvas.height !== height) canvas.height = height;
      gl.viewport(0, 0, width, height);
      const viewAspect = width / height;
      gl.uniform2f(u.crop, .96 * Math.min(1, viewAspect / imageAspect), .96 * Math.min(1, imageAspect / viewAspect));
    },
    draw(seconds: number) {
      gl.uniform1f(u.phase, (seconds % 96) * (2 * Math.PI / 96));
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    },
    dispose() {
      gl.deleteTexture(bitmap);
      gl.deleteBuffer(quad);
      gl.deleteProgram(program);
    },
  };
}
