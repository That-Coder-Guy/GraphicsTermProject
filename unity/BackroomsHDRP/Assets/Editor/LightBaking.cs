using System.Diagnostics;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.HighDefinition;
using Debug = UnityEngine.Debug;

/// <summary>
/// Baked lighting, which stops the ceiling lights' light from passing through walls. The realtime area
/// lights cast no shadows, so their light reaches the far side of walls.
/// </summary>
public static class LightBaking
{
    // Bake quality
    const float TexelsPermeter = 10f;
    const int DirectSamples = 64, IndirectSamples = 512;
    const int Bounces = 1;

    /// <summary>
    /// Makes Assets/Scenes/&lt;tag&gt;_baked.unity from the scene of the map named by -bakeMap, and leaves
    /// the map's own scene as it is. The textured display gets lightmap UVs, the ceiling lights become
    /// baked lights with shadows, ray-traced GI is turned off for the camera, and the lightmaps are baked.
    /// Exits Unity with code 1 when -bakeMap is missing or the bake fails.
    /// </summary>
    public static void Bake()
    {
        var tag = Argument("-bakeMap");
        if (tag == null) { Debug.LogError("[LightBaking] no -bakeMap <tag>"); EditorApplication.Exit(1); return; }
        Debug.Log($"[LightBaking] {tag}: {Bounces} bounce(s)");
        var clock = Stopwatch.StartNew();
        var scene = EditorSceneManager.OpenScene($"Assets/Scenes/{tag}.unity");
        var bakedPath = $"Assets/Scenes/{tag}_baked.unity";

        // Unpacked, because changes to a prefab instance's static flags made by script were not kept
        var textured = scene.GetRootGameObjects().First(g => g.name == tag);
        PrefabUtility.UnpackPrefabInstance(textured, PrefabUnpackMode.Completely, InteractionMode.AutomatedAction);
        var meshDir = $"Assets/Scenes/{tag}_baked_meshes";
        Directory.CreateDirectory(meshDir);
        foreach (var meshFilter in textured.GetComponentsInChildren<MeshFilter>(true))
        {
            var renderer = meshFilter.GetComponent<MeshRenderer>();
            // The glowing lenses stay out of the bake, because the area lights already carry their light
            if (meshFilter.name.Contains("lights") || renderer == null) continue;
            // A copy, so the prefab keeps its own
            var mesh = Object.Instantiate(meshFilter.sharedMesh);
            UnwrapParam.SetDefaults(out var unwrap);
            bool unwrapped = Unwrapping.GenerateSecondaryUVSet(mesh, unwrap);
            AssetDatabase.CreateAsset(mesh, $"{meshDir}/{meshFilter.name}.asset");
            meshFilter.sharedMesh = mesh;
            GameObjectUtility.SetStaticEditorFlags(meshFilter.gameObject, StaticEditorFlags.ContributeGI);
            renderer.receiveGI = ReceiveGI.Lightmaps;
            Debug.Log($"[LightBaking] lightmap UVs: {meshFilter.name}, {mesh.vertexCount} vertices, " +
                      $"unwrapped {unwrapped}, has UV2 {mesh.uv2.Length > 0}, " +
                      $"flags {GameObjectUtility.GetStaticEditorFlags(meshFilter.gameObject)}");
        }
        AssetDatabase.SaveAssets();
        Debug.Log($"[LightBaking] UVs done after {clock.Elapsed.TotalSeconds:0} s");

        var runner = Object.FindFirstObjectByType<BenchmarkRunner>();
        var lights = runner.SpawnFixtureLights();
        // The lightmapper traces shadows only for lights that have them turned on
        foreach (var light in lights.GetComponentsInChildren<Light>())
        {
            light.lightmapBakeType = LightmapBakeType.Baked;
            light.shadows = LightShadows.Soft;
        }
        runner.spawnFixtureLights = false;
        EditorUtility.SetDirty(runner);

        var cameraData = runner.GetComponent<HDAdditionalCameraData>();
        cameraData.renderingPathCustomFrameSettings.SetEnabled(FrameSettingsField.SSGI, false);
        cameraData.renderingPathCustomFrameSettingsOverrideMask.mask[(uint)FrameSettingsField.SSGI] = true;
        EditorUtility.SetDirty(cameraData);

        // Saved under the new name, so from here on the open scene is the copy
        EditorSceneManager.SaveScene(scene, bakedPath);
        var settings = new LightingSettings
        {
            name = tag + "_baked",
            bakedGI = true,
            realtimeGI = false,
            lightmapper = LightingSettings.Lightmapper.ProgressiveGPU,
            lightmapResolution = TexelsPermeter,
            lightmapPadding = 4,
            lightmapMaxSize = 4096,
            // Directional lightmaps store where each texel's light comes from as well, so bump and normal
            // maps still shade with the light's direction. They take twice the lightmap memory.
            directionalityMode = LightmapsMode.CombinedDirectional,
            maxBounces = Bounces,
            directSampleCount = DirectSamples,
            indirectSampleCount = IndirectSamples,
            ao = false,
            // Automatic filtering denoises the lightmaps
            filteringMode = LightingSettings.FilterMode.Auto,
            lightmapCompression = LightmapCompression.HighQuality,
        };
        var settingsPath = $"Assets/Scenes/{tag}_baked_lighting.asset";
        AssetDatabase.DeleteAsset(settingsPath);
        AssetDatabase.CreateAsset(settings, settingsPath);
        Lightmapping.lightingSettings = settings;
        var bakeClock = Stopwatch.StartNew();
        bool ok = Lightmapping.Bake();
        Debug.Log($"[LightBaking] bake {(ok ? "done" : "FAILED")} in {bakeClock.Elapsed.TotalSeconds:0} s, " +
                  $"{LightmapSettings.lightmaps.Length} lightmaps " +
                  string.Join(", ", LightmapSettings.lightmaps.Select(l => l.lightmapColor ? $"{l.lightmapColor.width}x{l.lightmapColor.height}" : "-")));
        EditorSceneManager.SaveScene(scene);
        Debug.Log($"[LightBaking] {bakedPath} saved, {clock.Elapsed.TotalSeconds:0} s in all");
        if (!ok) EditorApplication.Exit(1);
    }

    /// <summary>
    /// Reads the value that follows an option on Unity's command line.
    /// </summary>
    /// <param name="name">The option, such as -bakeMap.</param>
    /// <returns>The word after the option, or null when the option is not given.</returns>
    static string Argument(string name)
    {
        var args = System.Environment.GetCommandLineArgs();
        for (int i = 0; i + 1 < args.Length; i++) if (args[i] == name) return args[i + 1];
        return null;
    }
}
