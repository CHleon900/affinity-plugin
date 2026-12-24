# -*- coding: utf-8 -*-
"""原生（A 类）活滤镜目录：30 个 Affinity 原生滤镜 + 参数元数据。

生成方式：tmp/gen2_native.py 读取 2026-12-20 经 MCP execute_script 现场枚举的
参数清单（tmp/native_ranges.txt），套参数名启发式范围后落盘；默认值取自各个
XxxFilterParameters.create()，范围是给滑杆用的估计值，**不是 Affinity 官方上下限**，
界面上允许直接键入数值覆盖。枚举值取自 SDK 的 Enumeration（如 AddNoiseType）。
"""

FILTERS = [
    {
        "key": 'AddNoise', "en": 'AddNoise', "name": '添加噪点', "group": '风格',
        "params": [
            {"key": 'intensity', "name": '强度', "type": "num", "min": 0, "max": 100, "step": 1, "default": 0.0},
            {"key": 'noiseType', "name": '噪点类型', "type": "enum", "default": 0, "options": [(0, '高斯'), (1, '均匀')]},
        ],
    },
    {
        "key": 'BilateralBlur', "en": 'BilateralBlur', "name": '双边模糊', "group": '模糊',
        "params": [
            {"key": 'radius', "name": '半径', "type": "num", "min": 0, "max": 400, "step": 1, "default": 3.0},
            {"key": 'tolerance', "name": '容差', "type": "num", "min": 0, "max": 1, "step": 0.01, "default": 0.15},
        ],
    },
    {
        "key": 'Bloom', "en": 'Bloom', "name": '泛光', "group": '光效',
        "params": [
            {"key": 'shadowBlend', "name": '阴影混合', "type": "num", "min": 0, "max": 1, "step": 0.01, "default": 0.25},
            {"key": 'midtoneBlend', "name": '中间调混合', "type": "num", "min": 0, "max": 1, "step": 0.01, "default": 0.5},
            {"key": 'highlightBlend', "name": '高光混合', "type": "num", "min": 0, "max": 1, "step": 0.01, "default": 0.75},
            {"key": 'method', "name": '方法', "type": "enum", "default": 0, "options": [(0, '对比'), (1, '明亮')]},
            {"key": 'colour', "name": '颜色', "type": "num", "min": 0, "max": 1, "step": 0.01, "default": 0.5},
        ],
    },
    {
        "key": 'BoxBlur', "en": 'BoxBlur', "name": '盒状模糊', "group": '模糊',
        "params": [
            {"key": 'radius', "name": '半径', "type": "num", "min": 0, "max": 400, "step": 1, "default": 0.0},
        ],
    },
    {
        "key": 'Clarity', "en": 'Clarity', "name": '清晰度', "group": '锐化',
        "params": [
            {"key": 'strength', "name": '强度', "type": "num", "min": 0, "max": 100, "step": 1, "default": 0.0},
        ],
    },
    {
        "key": 'Defringe', "en": 'Defringe', "name": '去边', "group": '修复',
        "params": [
            {"key": 'hue', "name": '色相', "type": "num", "min": 0, "max": 6.2832, "step": 0.0175, "default": 4.7124},
            {"key": 'removeComplementary', "name": '移除互补色', "type": "bool", "default": False},
            {"key": 'tolerance', "name": '容差', "type": "num", "min": 0, "max": 1, "step": 0.01, "default": 0.5},
            {"key": 'radius', "name": '半径', "type": "num", "min": 0, "max": 400, "step": 1, "default": 30.0},
            {"key": 'edgeBrightnessThreshold', "name": '边缘亮度阈值', "type": "num", "min": 0, "max": 1, "step": 0.01, "default": 0.95},
        ],
    },
    {
        "key": 'Denoise', "en": 'Denoise', "name": '降噪', "group": '修复',
        "params": [
            {"key": 'luminance', "name": '明度降噪', "type": "num", "min": 0, "max": 100, "step": 1, "default": 0.0},
            {"key": 'luminanceDetail', "name": '明度细节', "type": "num", "min": 0, "max": 1, "step": 0.01, "default": 0.5},
            {"key": 'luminanceContribution', "name": '明度权重', "type": "num", "min": 0, "max": 1, "step": 0.01, "default": 1.0},
            {"key": 'colours', "name": '色彩降噪', "type": "num", "min": 0, "max": 100, "step": 1, "default": 0.0},
            {"key": 'coloursContribution', "name": '色彩权重', "type": "num", "min": 0, "max": 1, "step": 0.01, "default": 1.0},
        ],
    },
    {
        "key": 'DepthOfField', "en": 'DepthOfField', "name": '景深', "group": '模糊',
        "params": [
            {"key": 'mode', "name": 'mode', "type": "enum", "default": 0, "options": [(0, '椭圆'), (1, '移轴')]},
            {"key": 'radius', "name": '半径', "type": "num", "min": 0, "max": 400, "step": 1, "default": 0.0},
            {"key": 'vibrance', "name": 'vibrance', "type": "num", "min": -1, "max": 1, "step": 0.01, "default": 0.0},
            {"key": 'clarity', "name": 'clarity', "type": "num", "min": -1, "max": 1, "step": 0.01, "default": 0.0},
        ],
    },
    {
        "key": 'Diffuse', "en": 'Diffuse', "name": '漫射', "group": '风格',
        "params": [
            {"key": 'intensity', "name": '强度', "type": "num", "min": 0, "max": 100, "step": 1, "default": 0.0},
        ],
    },
    {
        "key": 'DiffuseGlow', "en": 'DiffuseGlow', "name": '漫射光晕', "group": '光效',
        "params": [
            {"key": 'radius', "name": '半径', "type": "num", "min": 0, "max": 400, "step": 1, "default": 10.0},
            {"key": 'intensity', "name": '强度', "type": "num", "min": 0, "max": 100, "step": 1, "default": 0.25},
            {"key": 'threshold', "name": '阈值', "type": "num", "min": 0, "max": 1, "step": 0.01, "default": 0.5},
            {"key": 'opacity', "name": '不透明度', "type": "num", "min": 0, "max": 1, "step": 0.01, "default": 0.5},
        ],
    },
    {
        "key": 'DustAndScratch', "en": 'DustAndScratch', "name": '尘埃与划痕', "group": '修复',
        "params": [
            {"key": 'radius', "name": '半径', "type": "num", "min": 0, "max": 400, "step": 1, "default": 0.0},
            {"key": 'tolerance', "name": '容差', "type": "num", "min": 0, "max": 1, "step": 0.01, "default": 0.0},
        ],
    },
    {
        "key": 'FieldBlur', "en": 'FieldBlur', "name": '场模糊', "group": '模糊',
        "params": [
            {"key": 'globalRadius', "name": 'globalRadius', "type": "num", "min": 0, "max": 400, "step": 1, "default": 0.0},
        ],
    },
    {
        "key": 'GaussianBlur', "en": 'GaussianBlur', "name": '高斯模糊', "group": '模糊',
        "params": [
            {"key": 'radius', "name": '半径', "type": "num", "min": 0, "max": 400, "step": 1, "default": 0.0},
        ],
    },
    {
        "key": 'Halftone', "en": 'Halftone', "name": '半色调', "group": '风格',
        "params": [
            {"key": 'cellSize', "name": '单元格', "type": "num", "min": 4, "max": 400, "step": 1, "default": 50.0},
            {"key": 'screenAngle', "name": '网角', "type": "num", "min": 0, "max": 6.2832, "step": 0.0175, "default": 0.7854},
            {"key": 'contrast', "name": '对比度', "type": "num", "min": 0, "max": 200, "step": 1, "default": 100.0},
            {"key": 'screenType', "name": '网点类型', "type": "enum", "default": 0, "options": [(0, '单色'), (1, '彩色'), (2, '线条'), (3, '圆形')]},
            {"key": 'dotType', "name": '网点形状', "type": "enum", "default": 0, "options": [(0, '余弦'), (1, '圆点'), (2, '线条')]},
            {"key": 'greyComponentReplacement', "name": '灰成分替换', "type": "num", "min": 0, "max": 1, "step": 0.01, "default": 0.0},
            {"key": 'underColourRemoval', "name": '底色去除', "type": "num", "min": 0, "max": 1, "step": 0.01, "default": 0.0},
        ],
    },
    {
        "key": 'HighPass', "en": 'HighPass', "name": '高反差保留', "group": '锐化',
        "params": [
            {"key": 'radius', "name": '半径', "type": "num", "min": 0, "max": 400, "step": 1, "default": 0.0},
        ],
    },
    {
        "key": 'LensBlur', "en": 'LensBlur', "name": '镜头模糊', "group": '模糊',
        "params": [
            {"key": 'radius', "name": '半径', "type": "num", "min": 0, "max": 400, "step": 1, "default": 0.0},
            {"key": 'numberOfBlades', "name": '光圈叶片', "type": "num", "min": 3, "max": 16, "step": 1, "default": 5.0},
            {"key": 'bladeCurvature', "name": '叶片曲率', "type": "num", "min": 0, "max": 1, "step": 0.01, "default": 0.0},
            {"key": 'bloomThreshold', "name": '泛光阈值', "type": "num", "min": 0, "max": 1, "step": 0.01, "default": 0.85},
            {"key": 'bloomFactor', "name": '泛光强度', "type": "num", "min": 0, "max": 3, "step": 0.01, "default": 0.0},
            {"key": 'bloomColour', "name": '泛光颜色', "type": "num", "min": 0, "max": 1, "step": 0.01, "default": 0.0},
        ],
    },
    {
        "key": 'MaximumBlur', "en": 'MaximumBlur', "name": '最大模糊', "group": '模糊',
        "params": [
            {"key": 'radius', "name": '半径', "type": "num", "min": 0, "max": 400, "step": 1, "default": 0.0},
        ],
    },
    {
        "key": 'MedianBlur', "en": 'MedianBlur', "name": '中值模糊', "group": '模糊',
        "params": [
            {"key": 'radius', "name": '半径', "type": "num", "min": 0, "max": 400, "step": 1, "default": 0.0},
        ],
    },
    {
        "key": 'MinimumBlur', "en": 'MinimumBlur', "name": '最小模糊', "group": '模糊',
        "params": [
            {"key": 'radius', "name": '半径', "type": "num", "min": 0, "max": 400, "step": 1, "default": 0.0},
        ],
    },
    {
        "key": 'MotionBlur', "en": 'MotionBlur', "name": '动感模糊', "group": '模糊',
        "params": [
            {"key": 'radius', "name": '半径', "type": "num", "min": 0, "max": 400, "step": 1, "default": 0.0},
            {"key": 'angle', "name": '角度', "type": "num", "min": -180, "max": 180, "step": 1, "default": 0.0},
        ],
    },
    {
        "key": 'PinchPunch', "en": 'PinchPunch', "name": '挤压与膨胀', "group": '变形',
        "params": [
            {"key": 'intensity', "name": '强度', "type": "num", "min": -100, "max": 100, "step": 1, "default": 0.0},
            {"key": 'radius', "name": '半径', "type": "num", "min": 0, "max": 400, "step": 1, "default": 128.0},
        ],
    },
    {
        "key": 'Pixelate', "en": 'Pixelate', "name": '像素化', "group": '风格',
        "params": [
            {"key": 'quantisation', "name": '量化', "type": "num", "min": 2, "max": 200, "step": 1, "default": 10.0},
        ],
    },
    {
        "key": 'RadialBlur', "en": 'RadialBlur', "name": '径向模糊', "group": '模糊',
        "params": [
            {"key": 'angle', "name": '角度', "type": "num", "min": -180, "max": 180, "step": 1, "default": 0.0},
        ],
    },
    {
        "key": 'Ripple', "en": 'Ripple', "name": '波纹', "group": '变形',
        "params": [
            {"key": 'intensity', "name": '强度', "type": "num", "min": 0, "max": 100, "step": 1, "default": 50.0},
        ],
    },
    {
        "key": 'ShadowsHighlights', "en": 'ShadowsHighlights', "name": '阴影与高光', "group": '光效',
        "params": [
            {"key": 'shadowsStrength', "name": '阴影强度', "type": "num", "min": -1, "max": 1, "step": 0.01, "default": 0.0},
            {"key": 'shadowsRange', "name": '阴影范围', "type": "num", "min": 0, "max": 1, "step": 0.01, "default": 0.5},
            {"key": 'shadowsRadius', "name": '阴影半径', "type": "num", "min": 0, "max": 400, "step": 1, "default": 0.0},
            {"key": 'highlightsStrength', "name": '高光强度', "type": "num", "min": -1, "max": 1, "step": 0.01, "default": 0.0},
            {"key": 'highlightsRange', "name": '高光范围', "type": "num", "min": 0, "max": 1, "step": 0.01, "default": 0.5},
            {"key": 'highlightsRadius', "name": '高光半径', "type": "num", "min": 0, "max": 400, "step": 1, "default": 0.0},
        ],
    },
    {
        "key": 'Spherical', "en": 'Spherical', "name": '球面化', "group": '变形',
        "params": [
            {"key": 'intensity', "name": '强度', "type": "num", "min": -100, "max": 100, "step": 1, "default": 0.0},
            {"key": 'radius', "name": '半径', "type": "num", "min": 0, "max": 400, "step": 1, "default": 128.0},
        ],
    },
    {
        "key": 'Twirl', "en": 'Twirl', "name": '旋转扭曲', "group": '变形',
        "params": [
            {"key": 'angle', "name": '角度', "type": "num", "min": -180, "max": 180, "step": 1, "default": 0.0},
            {"key": 'radius', "name": '半径', "type": "num", "min": 0, "max": 400, "step": 1, "default": 0.0},
        ],
    },
    {
        "key": 'UnsharpMask', "en": 'UnsharpMask', "name": '非锐化蒙版', "group": '锐化',
        "params": [
            {"key": 'radius', "name": '半径', "type": "num", "min": 0, "max": 400, "step": 1, "default": 0.0},
            {"key": 'threshold', "name": '阈值', "type": "num", "min": 0, "max": 1, "step": 0.01, "default": 0.0},
            {"key": 'factor', "name": '系数', "type": "num", "min": 0, "max": 10, "step": 0.05, "default": 0.5},
        ],
    },
    {
        "key": 'Vignette', "en": 'Vignette', "name": '暗角', "group": '光效',
        "params": [
            {"key": 'exposure', "name": '曝光', "type": "num", "min": -100, "max": 100, "step": 1, "default": 0.0},
            {"key": 'hardness', "name": '硬度', "type": "num", "min": 0, "max": 1, "step": 0.01, "default": 0.75},
            {"key": 'scale', "name": '缩放', "type": "num", "min": 0.1, "max": 4, "step": 0.01, "default": 1.0},
            {"key": 'shape', "name": 'shape', "type": "num", "min": 0, "max": 100, "step": 1, "default": 1.0},
        ],
    },
    {
        "key": 'Voronoi', "en": 'Voronoi', "name": '沃罗诺伊', "group": '风格',
        "params": [
            {"key": 'cellSize', "name": '单元格', "type": "num", "min": 4, "max": 400, "step": 1, "default": 50.0},
            {"key": 'lineWidth', "name": 'lineWidth', "type": "num", "min": 0, "max": 100, "step": 1, "default": 5.0},
        ],
    },
]

BY_KEY = {f["key"]: f for f in FILTERS}


def defaults(key):
    """该滤镜的默认参数（只含 UI 暴露的项）。"""
    f = BY_KEY.get(key) or {}
    return {p["key"]: p.get("default") for p in f.get("params", [])}

