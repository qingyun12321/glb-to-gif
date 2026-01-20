import os
import subprocess
import shutil
from PIL import Image

# --- 配置区 ---
BLENDER_PATH = "/mnt/c/Program Files/Blender Foundation/Blender 5.0/blender.exe"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
INPUT_DIR = os.path.join(BASE_DIR, "input")
OUTPUT_DIR = os.path.join(BASE_DIR, "output")
RENDER_DIR = os.path.join(BASE_DIR, "renders")
FPS = 24
DURATION = 2
TOTAL_FRAMES = FPS * DURATION
RESOLUTION_X = 800
RESOLUTION_Y = 800

def to_win_path(unix_path):
    """将 WSL 路径转换为 Windows 路径"""
    try:
        win_path = subprocess.check_output(['wslpath', '-w', os.path.abspath(unix_path)], encoding='utf-8').strip()
        return win_path
    except Exception:
        return os.path.abspath(unix_path)

# --- Blender 内部脚本 ---
BLENDER_SCRIPT = f"""
import bpy
import math
import mathutils
import os

def set_linear_interpolation_preference():
    prefs = getattr(bpy.context, "preferences", None)
    if not prefs or not getattr(prefs, "edit", None):
        return False
    if not hasattr(prefs.edit, "keyframe_new_interpolation_type"):
        return False
    try:
        prefs.edit.keyframe_new_interpolation_type = 'LINEAR'
        return True
    except Exception:
        return False

def force_linear_keyframes(obj):
    anim = getattr(obj, "animation_data", None)
    if not anim or not anim.action:
        return
    for fcurve in anim.action.fcurves:
        for kp in fcurve.keyframe_points:
            kp.interpolation = 'LINEAR'

def set_render_engine(scene):
    engine_prop = bpy.types.RenderSettings.bl_rna.properties.get("engine")
    if engine_prop:
        available = set(item.identifier for item in engine_prop.enum_items)
        for candidate in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE", "CYCLES", "BLENDER_WORKBENCH"):
            if candidate in available:
                scene.render.engine = candidate
                return
    try:
        scene.render.engine = "BLENDER_EEVEE"
    except Exception:
        pass

def ensure_white_world(scene):
    world = scene.world or bpy.data.worlds.new("World")
    scene.world = world
    world.use_nodes = True
    node_tree = world.node_tree
    bg_node = node_tree.nodes.get("Background")
    if not bg_node:
        bg_node = node_tree.nodes.new(type="ShaderNodeBackground")
    output = node_tree.nodes.get("World Output")
    if not output:
        output = node_tree.nodes.new(type="ShaderNodeOutputWorld")
    if not any(link.from_node == bg_node and link.to_node == output for link in node_tree.links):
        node_tree.links.new(bg_node.outputs["Background"], output.inputs["Surface"])
    bg_node.inputs[0].default_value = (1, 1, 1, 1)
    bg_node.inputs[1].default_value = 1.0

def setup_scene(glb_path, output_path):
    # 1. 强制清理场景
    bpy.ops.wm.read_factory_settings(use_empty=True)

    prefer_linear = set_linear_interpolation_preference()

    # 2. 导入 GLB
    bpy.ops.import_scene.gltf(filepath=glb_path)

    imported_objs = [obj for obj in bpy.context.scene.objects if obj.type == 'MESH']
    if not imported_objs:
        return

    # 3. 居中与对齐逻辑
    parent_empty = bpy.data.objects.new("ParentEmpty", None)
    bpy.context.collection.objects.link(parent_empty)

    all_coords = []
    for obj in imported_objs:
        obj.parent = parent_empty
        for v in obj.bound_box:
            all_coords.append(obj.matrix_world @ mathutils.Vector(v))

    min_coords = [min([c[i] for c in all_coords]) for i in range(3)]
    max_coords = [max([c[i] for c in all_coords]) for i in range(3)]
    center = mathutils.Vector([(min_coords[i] + max_coords[i]) / 2 for i in range(3)])
    size = max([(max_coords[i] - min_coords[i]) for i in range(3)])
    size = max(size, 1e-6)

    parent_empty.location = -center

    # 4. 相机设置
    cam_data = bpy.data.cameras.new("Camera")
    cam_obj = bpy.data.objects.new("Camera", cam_data)
    bpy.context.collection.objects.link(cam_obj)
    bpy.context.scene.camera = cam_obj

    hfov = max(cam_data.angle, 1e-6) / 2
    distance = (size / 2) / math.tan(hfov) * 1.3
    cam_obj.location = (0, -distance, 0)
    cam_obj.rotation_euler = (math.radians(90), 0, 0)

    # 5. 背景设置 (纯白)
    ensure_white_world(bpy.context.scene)

    # 灯光
    light_main_data = bpy.data.lights.new(name="MainLight", type='AREA')
    light_main_data.energy = 800 * (distance**1.5)
    light_main = bpy.data.objects.new(name="MainLight", object_data=light_main_data)
    bpy.context.collection.objects.link(light_main)
    light_main.location = (distance, -distance, distance)

    con = light_main.constraints.new(type='TRACK_TO')
    con.target = parent_empty
    con.track_axis = 'TRACK_NEGATIVE_Z'
    con.up_axis = 'UP_Y'

    # 6. 动画设置 (2s 一圈)
    parent_empty.rotation_mode = 'XYZ'
    parent_empty.rotation_euler[2] = 0
    parent_empty.keyframe_insert(data_path="rotation_euler", index=2, frame=1)
    parent_empty.rotation_euler[2] = math.radians(360)
    # frame 为总帧数 + 1 保证最后一帧不重复
    parent_empty.keyframe_insert(data_path="rotation_euler", index=2, frame={TOTAL_FRAMES} + 1)

    if not prefer_linear:
        force_linear_keyframes(parent_empty)

    # 7. 渲染参数
    scene = bpy.context.scene
    set_render_engine(scene)
    scene.render.resolution_x = {RESOLUTION_X}
    scene.render.resolution_y = {RESOLUTION_Y}
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGBA'
    scene.render.film_transparent = False
    scene.frame_start = 1
    scene.frame_end = {TOTAL_FRAMES}
    if output_path and not output_path.endswith(os.sep):
        output_path += os.sep
    scene.render.filepath = output_path

    bpy.ops.render.render(animation=True)

import sys
argv = sys.argv
if "--" in argv:
    args = argv[argv.index("--") + 1:]
    setup_scene(args[0], args[1])
"""

def process_all_glbs():
    if not os.path.exists(INPUT_DIR):
        print(f"输入文件夹不存在: {INPUT_DIR}")
        return
    if not os.path.exists(OUTPUT_DIR):
        os.makedirs(OUTPUT_DIR)
    if not os.path.exists(RENDER_DIR):
        os.makedirs(RENDER_DIR)

    glb_files = [f for f in os.listdir(INPUT_DIR) if f.lower().endswith('.glb')]
    if not glb_files:
        print("未找到 GLB 文件")
        return

    script_path = os.path.join(BASE_DIR, "temp_render_script.py")
    with open(script_path, "w", encoding="utf-8") as f:
        f.write(BLENDER_SCRIPT)

    win_script_path = to_win_path(script_path)

    for glb in glb_files:
        name = os.path.splitext(glb)[0]
        gif_path = os.path.join(OUTPUT_DIR, f"{name}.gif")
        if os.path.exists(gif_path):
            print(f"[跳过] 已存在: {gif_path}")
            continue
        print(f"\n[处理中] {glb} ...")

        temp_frame_dir = os.path.join(RENDER_DIR, f"temp_{name}")
        if os.path.exists(temp_frame_dir):
            shutil.rmtree(temp_frame_dir)
        os.makedirs(temp_frame_dir)

        glb_path = os.path.join(INPUT_DIR, glb)
        win_glb_path = to_win_path(glb_path)
        win_output_dir = to_win_path(temp_frame_dir) + "\\"

        try:
            # 运行 Blender
            result = subprocess.run([
                BLENDER_PATH,
                "--background",
                "--factory-startup",
                "--python", win_script_path,
                "--", win_glb_path, win_output_dir
            ], capture_output=True, text=True)

            if result.returncode != 0:
                print(f"渲染失败: {glb} (Blender 退出码 {result.returncode})")
                if result.stderr:
                    print(result.stderr.strip())
                continue

            # 合成 GIF
            files = sorted([f for f in os.listdir(temp_frame_dir) if f.endswith(".png")])
            if not files:
                print(f"渲染失败: {glb} (未生成图片)")
                continue

            images = []
            for file in files:
                file_path = os.path.join(temp_frame_dir, file)
                with Image.open(file_path) as img:
                    if img.mode == 'RGBA':
                        bg = Image.new('RGB', img.size, (255, 255, 255))
                        bg.paste(img, mask=img.getchannel('A'))
                        images.append(bg)
                    else:
                        images.append(img.convert('RGB'))

            if images:
                images[0].save(
                    gif_path,
                    save_all=True,
                    append_images=images[1:],
                    duration=1000 / FPS,
                    loop=0,
                    optimize=True
                )
                print(f"成功生成: {gif_path}")

            shutil.rmtree(temp_frame_dir)

        except Exception as e:
            print(f"程序出错: {e}")

    if os.path.exists(script_path):
        os.remove(script_path)

if __name__ == "__main__":
    process_all_glbs()
