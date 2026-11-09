; vs.1.1 — transform v0 (position) by the matrix in c0..c3, modulate color v1 by c4
vs.1.1
dcl_position v0
dcl_color v1
def c4, 0.9, 0.9, 1.0, 1.0
dp4 oPos.x, v0, c0
dp4 oPos.y, v0, c1
dp4 oPos.z, v0, c2
dp4 oPos.w, v0, c3
mul oD0, v1, c4
