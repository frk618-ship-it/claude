"""Builds every model of 鍍膜工坊 3D in Blender, bakes ambient occlusion into vertex colours, and exports
../models.glb (used by the game) and sputter-chamber.blend (for editing by hand).

Run: uv run --python 3.13 --with bpy==5.2.6 python build.py   (about 20 s; preview.png is not committed)
"""
import bpy, bmesh, math, os, random
from mathutils import noise, Vector
OUT=os.path.dirname(os.path.abspath(__file__)); GLB=os.path.join(OUT,'..','models.glb'); PI=math.pi
bpy.ops.wm.read_factory_settings(use_empty=True)
sc=bpy.context.scene
def mat(n,c,metal=0.,rough=.5,emit=0):
    m=bpy.data.materials.new(n); m.use_nodes=True; b=next(x for x in m.node_tree.nodes if x.type=='BSDF_PRINCIPLED')
    rgb=[int(c[i:i+2],16)/255 for i in (1,3,5)]; lin=[(v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4) for v in rgb]
    b.inputs['Base Color'].default_value=(*lin,1); b.inputs['Metallic'].default_value=metal; b.inputs['Roughness'].default_value=rough
    if emit: b.inputs['Emission Color'].default_value=(*lin,1); b.inputs['Emission Strength'].default_value=emit
    return m
STEEL=mat('steel','#b9c2c7',.85,.32); DARK=mat('darksteel','#566067',.8,.42); WALL=mat('wall','#8d5a86',.35,.5); FLOOR=mat('floor','#6a4470',.3,.45)
COPPER=mat('copper','#c9743a',.9,.28); PAINT=mat('paint','#ffffff',.75,.3); WAF=mat('wafer','#6f83e6',.6,.18); INK=mat('ink','#1d0d1c',0,.35)
WHITE=mat('white','#ffffff',0,.3); GLOW=mat('glow','#ff8fd0',0,.5,3); DUST=mat('dust','#2b1f27',0,.95); RED=mat('dusteye','#ff5c93',0,.4,2); GOLD=mat('gold','#f4b720',.4,.35)
def fin(name,m,bev=0,smooth=True,seg=2):
    o=bpy.context.object; o.name=name; o.data.name=name; o.data.materials.clear(); o.data.materials.append(m)
    bpy.ops.object.transform_apply(location=False,rotation=True,scale=True)
    if bev:
        b=o.modifiers.new('b','BEVEL'); b.width=bev; b.segments=seg; b.limit_method='ANGLE'; bpy.ops.object.modifier_apply(modifier='b')
    if smooth: bpy.ops.object.shade_smooth_by_angle(angle=math.radians(40))
    return o
def cyl(n,m,r,h,loc=(0,0,0),rot=(0,0,0),v=48,bev=0): bpy.ops.mesh.primitive_cylinder_add(radius=r,depth=h,location=loc,rotation=rot,vertices=v); return fin(n,m,bev)
def tor(n,m,R,r,loc=(0,0,0),rot=(0,0,0),a=48,b=10): bpy.ops.mesh.primitive_torus_add(major_radius=R,minor_radius=r,location=loc,rotation=rot,major_segments=a,minor_segments=b); return fin(n,m)
def ball(n,m,r,loc=(0,0,0),sc_=(1,1,1),s=24): bpy.ops.mesh.primitive_uv_sphere_add(radius=r,location=loc,segments=s,ring_count=s//2); bpy.context.object.scale=sc_; return fin(n,m)
def join(name,obs):
    bpy.ops.object.select_all(action='DESELECT')
    for o in obs:o.select_set(True)
    # keep the origin at the world origin of the part
    bpy.context.view_layer.objects.active=obs[0]; bpy.ops.object.join(); o=bpy.context.object; o.name=name; o.data.name=name
    bpy.ops.object.transform_apply(location=True,rotation=True,scale=True); return o
def shell(n,m,r,z0,z1,a0,a1,seg,rows):
    """Curved wall section seen from inside, a0..a1 in degrees."""
    v=[(r*math.cos(math.radians(a0+(a1-a0)*i/seg)),r*math.sin(math.radians(a0+(a1-a0)*i/seg)),z0+(z1-z0)*j/rows) for j in range(rows+1) for i in range(seg+1)]
    f=[(j*(seg+1)+i+1,j*(seg+1)+i,(j+1)*(seg+1)+i,(j+1)*(seg+1)+i+1) for j in range(rows) for i in range(seg)]
    me=bpy.data.meshes.new(n); me.from_pydata(v,[],f); o=bpy.data.objects.new(n,me); sc.collection.objects.link(o)
    bpy.ops.object.select_all(action='DESELECT'); o.select_set(True); bpy.context.view_layer.objects.active=o; return fin(n,m)
def arc(n,m,R,r,z,a0,a1):
    cu=bpy.data.curves.new(n,'CURVE'); cu.dimensions='3D'; cu.bevel_depth=r; cu.bevel_resolution=3; cu.use_fill_caps=True
    sp=cu.splines.new('POLY'); N=56; sp.points.add(N)
    for i in range(N+1):
        a=math.radians(a0+(a1-a0)*i/N); sp.points[i].co=(R*math.cos(a),R*math.sin(a),z,1)
    o=bpy.data.objects.new(n,cu); sc.collection.objects.link(o); bpy.ops.object.select_all(action='DESELECT'); o.select_set(True)
    bpy.context.view_layer.objects.active=o; bpy.ops.object.convert(target='MESH'); return fin(n,m)

# ---- chamber: open towards the camera (-Y) ----
R=6.4; A0,A1=-8,188; p=[]
p.append(shell('w',WALL,R,0,9.4,A0,A1,72,24))
bpy.ops.mesh.primitive_grid_add(x_subdivisions=56,y_subdivisions=56,size=2*R)
o=bpy.context.object
for v in o.data.vertices:   # square grid -> disc
    x,y=v.co.x/R,v.co.y/R; v.co.x=R*x*math.sqrt(1-y*y/2); v.co.y=R*y*math.sqrt(1-x*x/2)
p.append(fin('f',FLOOR))
p.append(cyl('base',STEEL,R+.55,.8,(0,0,-.42),v=96,bev=.12))
p.append(tor('lip',GOLD,R+.3,.12,(0,0,.02),a=96))
for z in (.35,3.1,6.0,9.2): p.append(arc('rib',STEEL,R-.05,.16 if z<9 else .28,z,A0,A1))
for a in (-8,188):
    q=math.radians(a); p.append(cyl('post',STEEL,.34,9.6,(R*math.cos(q),R*math.sin(q),4.7),v=32,bev=.05))
for a in (52,128):          # viewports
    q=math.radians(a); c=Vector((math.cos(q),math.sin(q),0)); rot=(PI/2,0,q+PI/2)
    p.append(tor('vp',STEEL,.95,.17,(*(c*(R-.12)).xy,4.55),rot)); p.append(cyl('vg',GLOW,.88,.05,(*(c*(R-.1)).xy,4.55),rot))
    for i in range(10):
        t=i*PI/5; side=Vector((-c.y,c.x,0)); w=c*(R-.24)+side*(1.13*math.cos(t)); p.append(ball('vb',DARK,.075,(w.x,w.y,4.55+1.13*math.sin(t)),s=8))
for a in range(8,180,12):   # wall bolts
    q=math.radians(a); p.append(ball('bo',DARK,.1,((R-.2)*math.cos(q),(R-.2)*math.sin(q),3.1),s=8))
for a in (22,158):          # argon inlets
    q=math.radians(a); c=Vector((math.cos(q),math.sin(q),0)); p.append(cyl('gas',COPPER,.13,3.6,(*(c*(R-.35)).xy,1.9),v=20)); p.append(ball('noz',COPPER,.26,(*(c*(R-.35)).xy,3.75),s=16))
for i in range(36):         # floor bolts
    q=i*PI/18; p.append(ball('fb',STEEL,.075,((R-.4)*math.cos(q),(R-.4)*math.sin(q),.02),s=8))
for r in (2.1,4.2): p.append(tor('ring',DARK,r,.035,(0,0,.01),a=80,b=6))
chamber=join('chamber',p)

# ---- sputter gun: faces down, origin at the target face ----
g=[cyl('s',STEEL,.24,2.6,(0,0,1.85),v=24),cyl('h',STEEL,1.25,.42,(0,0,.56),bev=.09),cyl('bp',COPPER,1.4,.2,(0,0,.26),bev=.05),tor('cl',STEEL,1.27,.1,(0,0,.12))]
for i in range(8): g.append(cyl('bt',DARK,.09,.12,(1.05*math.cos(i*PI/4),1.05*math.sin(i*PI/4),.8),v=6))
gun=join('gun',g)
bpy.ops.mesh.primitive_cylinder_add(radius=1.17,depth=.24,vertices=64,location=(0,0,.06)); target=fin('target',PAINT,.04)
# magnetron racetrack groove worn into the target face
race=tor('race',INK,.68,.05,(0,0,-.055),a=56,b=8); target=join('target',[target]); race=join('racetrack',[race])

# ---- wafer mascot ----
w=[cyl('c',DARK,.86,.24,(0,0,-.24),bev=.05),cyl('st',STEEL,.2,1.0,(0,0,-.8),v=24),tor('co',COPPER,.88,.05,(0,0,-.3))]
holder=join('holder',w)
bpy.ops.mesh.primitive_cylinder_add(radius=1.12,depth=.34,vertices=72,location=(0,0,0)); wafer=fin('wafer',WAF,.09,seg=4)
f=[]
for x in (-.36,.36): f+= [ball('e',INK,.115,(x,-1.055,.02),(1,.5,1.15),16),ball('hl',WHITE,.04,(x-.03,-1.115,.07),s=10)]
smile=[]
bpy.ops.mesh.primitive_torus_add(major_radius=.12,minor_radius=.028,major_segments=32,minor_segments=8,location=(0,-1.12,.01),rotation=(PI/2,0,0)); s=fin('m',INK)
bm=bmesh.new(); bm.from_mesh(s.data); bmesh.ops.delete(bm,geom=[v for v in bm.verts if v.co.z>.005],context='VERTS'); bm.to_mesh(s.data); bm.free()
face=join('face',f+[s])
bpy.ops.mesh.primitive_cylinder_add(radius=1.04,depth=1,vertices=64,location=(0,0,.5)); film=join('film',[fin('film',PAINT)])

# ---- atoms, labels, dust ----
atom=ball('atom',PAINT,.46,s=32)
fp=next((q for q in ('/usr/share/fonts/opentype/inter/InterDisplay-Bold.otf','/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf') if os.path.exists(q)),None)
font=bpy.data.fonts.load(fp) if fp else None; labels=[]
for t in ('Ti','Cu','Ag','Au','Ta','Ni','ITO'):
    cu=bpy.data.curves.new('T_'+t,'FONT'); cu.body=t; cu.size=.5 if len(t)<3 else .38; cu.extrude=.05; cu.bevel_depth=.012; cu.resolution_u=3; cu.align_x='CENTER'; cu.align_y='CENTER'
    if font: cu.font=font
    o=bpy.data.objects.new('T_'+t,cu); sc.collection.objects.link(o); bpy.ops.object.select_all(action='DESELECT'); o.select_set(True); bpy.context.view_layer.objects.active=o
    bpy.ops.object.convert(target='MESH'); o=bpy.context.object; o.rotation_euler=(PI/2,0,0); o=fin('T_'+t,INK,smooth=False); labels.append(o)
bpy.ops.mesh.primitive_ico_sphere_add(radius=.36,subdivisions=4); d=bpy.context.object; random.seed(4)
sp=[Vector((random.gauss(0,1),random.gauss(0,1),random.gauss(0,1))).normalized() for _ in range(26)]
for v in d.data.vertices:
    n=v.co.normalized(); k=max(max(0,n.dot(q)-.9)/.1 for q in sp); v.co=n*(.34+.24*k**1.6+.03*noise.noise(n*4))
d=fin('d',DUST); dust=join('dust',[d]+[ball('de',RED,.075,(x,-.36,.06),s=12) for x in (-.13,.13)])

# ---- bake ambient occlusion into vertex colours (Cycles) ----
sc.render.engine='CYCLES'; sc.cycles.device='CPU'; sc.cycles.samples=48
sc.world=bpy.data.worlds.new('w'); sc.world.light_settings.distance=2.2
sc.render.bake.target='VERTEX_COLORS'
allm=[chamber,gun,target,race,holder,wafer,face,film,atom,dust,*labels]
for o in (chamber,gun,holder):
    for q in allm:q.hide_render=q is not o
    c=o.data.color_attributes.new('Col','FLOAT_COLOR','POINT'); o.data.color_attributes.active_color=c
    bpy.ops.object.select_all(action='DESELECT'); o.select_set(True); bpy.context.view_layer.objects.active=o
    bpy.ops.object.bake(type='AO')
    a=[c.data[i].color[0] for i in range(len(c.data))]; print('AO',o.name,len(a),round(min(a),2),round(sum(a)/len(a),2))
    for i,v in enumerate(a): c.data[i].color=(.25+.75*v,)*3+(1,)
bpy.ops.object.select_all(action='SELECT')
bpy.ops.export_scene.gltf(filepath=GLB,export_format='GLB',export_yup=True,export_apply=True,export_vertex_color='ACTIVE',export_all_vertex_colors=False,export_texcoords=False,export_animations=False)
print('GLB KB',os.path.getsize(GLB)//1024,'tris',sum(len(q.vertices)-2 for o in allm for q in o.data.polygons))

# ---- arrange a staged scene for the .blend file and preview ----
for q in allm:q.hide_render=False
def put(o,loc,rot=(0,0,0),m=None,s=1):
    n=o.copy(); n.data=o.data.copy() if m else o.data; n.location=loc; n.rotation_euler=rot; n.scale=(s,)*3; sc.collection.objects.link(n)
    if m:n.data.materials[0]=m
    return n
C={'Ta':mat('Ta','#6f7bf0',.75,.3),'Cu':mat('Cu','#e8783a',.75,.3),'Au':mat('Au','#ffc928',.75,.3)}
for m,x,y in (('Cu',-3.7,1.6),('Ta',0,3.2),('Au',3.7,1.6)):
    r=(.38 if x else .5,x*.09,0); put(gun,(x,y,7.6),r); put(target,(x,y,7.6),r,C[m]); put(race,(x,y,7.6),r)
for m,l in (('Cu',(-2.4,0,4.6)),('Cu',(-1,-1.6,2.3)),('Ta',(.7,1.4,5)),('Au',(2.6,-.4,3.4))): put(atom,l,m=C[m]); put(next(q for q in labels if q.name=='T_'+m),(l[0],l[1]-.45,l[2]))
put(dust,(1.6,-1.5,1.9))
for o in (wafer,face,holder): put(o,(-.9,-1.8,1.05))
for o in allm:
    if o is not chamber:o.hide_render=True;o.hide_viewport=True
def light(t,loc,e,c,size=3):
    l=bpy.data.lights.new('l',t); l.energy=e; l.color=c
    if t=='AREA':l.size=size
    o=bpy.data.objects.new('l',l); o.location=loc; o.rotation_euler=(Vector((0,0,2))-Vector(loc)).to_track_quat('-Z','Y').to_euler(); sc.collection.objects.link(o)
light('AREA',(-5,-9,11),1500,(1,.95,.9),5); light('POINT',(0,2,6.6),500,(1,.35,.75)); light('AREA',(7,-6,5),350,(1,.7,.9),4)
nt=sc.world; nt.use_nodes=True; next(x for x in nt.node_tree.nodes if x.type=='BACKGROUND').inputs[0].default_value=(.75,.5,.12,1)
cam=bpy.data.cameras.new('cam'); cam.lens=38; co=bpy.data.objects.new('cam',cam); co.location=(0,-17,11); co.rotation_euler=(Vector((0,0,3.7))-co.location).to_track_quat('-Z','Y').to_euler(); sc.collection.objects.link(co); sc.camera=co
sc.render.resolution_x=900; sc.render.resolution_y=800; sc.cycles.samples=40; sc.cycles.use_denoising=True; sc.view_settings.view_transform='AgX'
bpy.ops.wm.save_as_mainfile(filepath=OUT+'/sputter-chamber.blend',compress=True)
sc.render.filepath=OUT+'/preview.png'; bpy.ops.render.render(write_still=True)
