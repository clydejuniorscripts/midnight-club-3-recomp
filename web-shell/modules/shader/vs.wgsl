// generated from vs.1.1 by vs2wgsl.py
struct VSIn {
  @location(0) v0: vec4f,
  @location(1) v1: vec4f,
};
struct VSOut {
  @builtin(position) oPos: vec4f,
  @location(0) oD0: vec4f,
};
@group(0) @binding(0) var<uniform> C: array<vec4f, 96>;
const def4 = vec4f(0.9, 0.9, 1.0, 1.0);
@vertex fn main(inp: VSIn) -> VSOut {
  var v0 = inp.v0;
  var v1 = inp.v1;
  var oPos = vec4f(0.0, 0.0, 0.0, 1.0);
  var oD0 = vec4f(0.0);
  { let _t = vec4f(dot(v0, C[0]));
    oPos.x = _t.x;
  }
  { let _t = vec4f(dot(v0, C[1]));
    oPos.y = _t.y;
  }
  { let _t = vec4f(dot(v0, C[2]));
    oPos.z = _t.z;
  }
  { let _t = vec4f(dot(v0, C[3]));
    oPos.w = _t.w;
  }
  oD0 = (v1 * def4);
  var o: VSOut; o.oPos = oPos;
  o.oD0 = oD0;
  return o;
}
