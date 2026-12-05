using System.IO;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.HighDefinition;

/// <summary>
/// One-time project setup, already applied to the committed settings. Creates the HDRP asset with
/// ray tracing on, selects DirectX 12, which DXR needs, and linear color. Then builds the global
/// volume profile with ray-traced GI and AO, fixed exposure and no sky, so there is no ambient light.
/// </summary>
public static class HdrpSetup
{
    public const string AssetPath = "Assets/Settings/HDRPAsset.asset";
    public const string VolumePath = "Assets/Settings/BackroomsVolume.asset";
    // A lower exposure value gives a brighter image
    public const float FixedExposureEV = 2.5f;

    /// <summary>
    /// Sets up the HDRP pipeline asset, the Windows player settings and the global volume profile.
    /// </summary>
    public static void Configure()
    {
        Directory.CreateDirectory("Assets/Settings");

        // The pipeline asset with ray tracing support turned on. The HDRP wizard flips this same property.
        var asset = AssetDatabase.LoadAssetAtPath<HDRenderPipelineAsset>(AssetPath);
        if (asset == null)
        {
            asset = ScriptableObject.CreateInstance<HDRenderPipelineAsset>();
            AssetDatabase.CreateAsset(asset, AssetPath);
        }
        var so = new SerializedObject(asset);
        so.FindProperty("m_RenderPipelineSettings.supportRayTracing").boolValue = true;
        // Screen-space and ray-traced global illumination share this switch
        so.FindProperty("m_RenderPipelineSettings.supportSSGI").boolValue = true;
        // Many ceiling lights can be in view at once. The defaults are 64 area lights on screen and 8
        // per ray-tracing cluster cell, and 1024 is HDRP's ceiling for area lights.
        SetInt(so, "m_RenderPipelineSettings.lightLoopSettings.maxAreaLightsOnScreen", 1024);
        SetInt(so, "m_RenderPipelineSettings.lightLoopSettings.maxLightsPerClusterCell", 24);
        // The area lights cast no shadows, so no screen-space shadows are needed
        so.FindProperty("m_RenderPipelineSettings.hdShadowInitParams.supportScreenSpaceShadows").boolValue = false;
        so.ApplyModifiedPropertiesWithoutUndo();
        EditorUtility.SetDirty(asset);

        GraphicsSettings.defaultRenderPipeline = asset;
        QualitySettings.renderPipeline = null;

        PlayerSettings.SetUseDefaultGraphicsAPIs(BuildTarget.StandaloneWindows64, false);
        PlayerSettings.SetGraphicsAPIs(BuildTarget.StandaloneWindows64, new[] { GraphicsDeviceType.Direct3D12 });
        PlayerSettings.colorSpace = ColorSpace.Linear;
        PlayerSettings.runInBackground = true;

        CreateVolumeProfile();
        AssetDatabase.SaveAssets();
        Debug.Log("[HdrpSetup] done: RT supported = " + asset.currentPlatformRenderPipelineSettings.supportRayTracing);
    }

    /// <summary>
    /// Adds a volume component to a profile and saves it inside the profile asset. Volume components
    /// made by script are only kept if they are saved there.
    /// </summary>
    /// <typeparam name="T">The kind of volume component, such as Exposure.</typeparam>
    /// <param name="profile">The volume profile that gets the component.</param>
    /// <returns>The new component, ready for its settings.</returns>
    static T Add<T>(VolumeProfile profile) where T : VolumeComponent
    {
        var component = profile.Add<T>(false);
        component.name = typeof(T).Name;
        AssetDatabase.AddObjectToAsset(component, profile);
        return component;
    }

    /// <summary>
    /// Sets a whole number setting of an asset, or logs a warning if the setting does not exist.
    /// </summary>
    /// <param name="so">The asset opened as a serialized object.</param>
    /// <param name="path">The setting's property path, such as m_RenderPipelineSettings.lightLoopSettings.maxAreaLightsOnScreen.</param>
    /// <param name="value">The new value.</param>
    static void SetInt(SerializedObject so, string path, int value)
    {
        var prop = so.FindProperty(path);
        if (prop == null) { Debug.LogWarning("[HdrpSetup] missing property " + path); return; }
        prop.intValue = value;
    }

    /// <summary>
    /// Overrides a volume setting that is only reachable through a private field. Two of the GI
    /// settings are read-only properties, and their writable parameter is a private field.
    /// </summary>
    /// <typeparam name="T">The type of the setting's value.</typeparam>
    /// <param name="component">The volume component that holds the setting.</param>
    /// <param name="field">The private field's name, such as m_FullResolution.</param>
    /// <param name="value">The new value.</param>
    static void SetPrivate<T>(VolumeComponent component, string field, T value)
    {
        var info = component.GetType().GetField(field, System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Instance);
        if (info == null) { Debug.LogWarning("[HdrpSetup] missing field " + field); return; }
        ((VolumeParameter<T>)info.GetValue(component)).Override(value);
    }

    /// <summary>
    /// Makes the global volume profile from scratch. No sky, fixed exposure, ray-traced GI and AO,
    /// a wider light cluster, no motion blur, little bloom and ACES tone mapping.
    /// </summary>
    static void CreateVolumeProfile()
    {
        if (File.Exists(VolumePath)) AssetDatabase.DeleteAsset(VolumePath);
        var profile = ScriptableObject.CreateInstance<VolumeProfile>();
        AssetDatabase.CreateAsset(profile, VolumePath);

        // No sky at all, so there is nothing for the ambient or environment lighting to come from
        var env = Add<VisualEnvironment>(profile);
        env.skyType.Override(0);

        // Fixed exposure, like a camera with locked settings, so dark places stay dark instead of the
        // image brightening to compensate. EV 2.5 is about where automatic exposure settled in lit
        // rooms. An exposure floor of EV 2 left them unchanged and EV 3 darkened them.
        var exposure = Add<Exposure>(profile);
        exposure.mode.Override(ExposureMode.Fixed);
        exposure.fixedExposure.Override(FixedExposureEV);

        // Ray-traced global illumination, so light from the emissive panels bounces around
        var gi = Add<GlobalIllumination>(profile);
        gi.enable.Override(true);
        gi.tracing.Override(RayCastingMode.RayTracing);
        gi.mode.Override(RayTracingMode.Quality);
        gi.bounceCount.Override(1);
        gi.sampleCount.Override(2);
        SetPrivate(gi, "m_FullResolution", true);
        SetPrivate(gi, "m_ClampValue", 100f);

        // Ray-traced effects only know about lights inside this range of the camera, 10 m by default.
        // Widen it so distant walls still pass their direct light on to the ceiling.
        var cluster = Add<LightCluster>(profile);
        cluster.cameraClusterRange.Override(40f);

        // Ray-traced ambient occlusion
        var ao = Add<ScreenSpaceAmbientOcclusion>(profile);
        ao.rayTracing.Override(true);
        ao.intensity.Override(1f);

        // The default volume blurs motion heavily, which smears screenshots and hides detail
        var blur = Add<MotionBlur>(profile);
        blur.intensity.Override(0f);

        // Default bloom smeared the bright panels into a haze over the whole frame
        var bloom = Add<Bloom>(profile);
        bloom.intensity.Override(0.02f);

        var tone = Add<Tonemapping>(profile);
        tone.mode.Override(TonemappingMode.ACES);

        EditorUtility.SetDirty(profile);
        AssetDatabase.SaveAssets();
    }
}
