#nullable enable
using System;
using System.Collections.Generic;
using InfiniCrafterLocal.Common.Models;
using InfiniCrafterLocal.Content.Projectiles;
using Microsoft.Xna.Framework;
using Microsoft.Xna.Framework.Graphics;
using Terraria;

namespace InfiniCrafterLocal.Common.VFX;

internal readonly record struct VfxTrailPose(float Rotation,Vector2 Scale,SpriteEffects Effects,float GfxOffY,Vector2 Origin);
internal readonly record struct VfxTrailSample(ulong Tick,Vector2 Position,VfxTrailPose? Pose);
public sealed partial class InfiniVfxState
{
    internal ulong LastTrailUpdate = ulong.MaxValue;
    internal readonly Dictionary<string,List<VfxTrailSample>> TrailHistory=new(StringComparer.Ordinal);
}
public static partial class InfiniVfxRuntime
{
    internal static Texture2D? TrailTexture(GeneratedItemData data,string entityId,VfxHistoryTrailSpec trail,out SpritePresentationSelection selected)
    {
        var texture=trail.Texture!;
        if(texture.Source is "asset" or "library") {
            string path=InfiniDetachedVfxSystem.ResolveMaterialTexture(data,entityId,texture);
            selected=new(path,null,null,TextureLocalPose:true);
        } else selected=SpritePresentation.Resolve(data,entityId,texture.Source);
        return string.IsNullOrEmpty(selected.Path)?null:InfiniDetachedVfxSystem.MaterialTexture(selected.Path,texture.Source=="library"?texture.AssetId:null);
    }
    internal static VfxTrailPose? CaptureTrailPose(Texture2D texture,Projectile projectile,RuntimeEntitySpec? entity,
        SpritePresentationSelection selected,VfxHistoryTrailSpec trail)
    {
        float scale=trail.Scale!.Value;
        if(scale<=0)return null;
        if(!selected.TextureLocalPose&&(!selected.RenderSizePx.HasValue||!selected.ForwardAngleDegrees.HasValue))return null;
        SpriteEffects effects=projectile.spriteDirection<0?SpriteEffects.FlipHorizontally:SpriteEffects.None;
        float rotation=selected.ProjectileRotation(entity,projectile.rotation,effects);
        float bodyScale=selected.TextureLocalPose?projectile.scale:GeneratedProjectile.BodyDrawScale(entity,projectile.scale);
        float drawScale=bodyScale*scale*selected.FrameScale(texture.Width,texture.Height);
        if(!float.IsFinite(drawScale)||drawScale<=0)return null;
        // Only a copy of the actual body shares its hand pivot. An independently
        // selected item texture can be valid even when it declares no grip.
        string source=trail.Texture!.Source;
        bool bodyCopy=source=="entity" || source=="item" && entity?.Visual.AssetMode=="reuse_item_icon";
        Vector2 origin=bodyCopy && projectile.ModProjectile is GeneratedProjectile generated
            ? generated.MotionSpriteOrigin(selected,texture.Width,texture.Height,drawScale,effects,rotation)
            : new Vector2(texture.Width*.5f,texture.Height*.5f);
        return new(rotation,new Vector2(drawScale),effects,projectile.gfxOffY,origin);
    }
    internal static bool TryExplicitTrailTip(Projectile projectile,GeneratedItemData data,string entityId,out Vector2 tip)
    {
        var entity=data.RuntimeProgram.TryGetEntity(entityId);
        bool beam=entity?.BeamGeometry is not null;
        bool lash=entity?.LashGeometry is not null;
        if(beam||lash) {
            tip=default;
            if(projectile.ModProjectile is not GeneratedProjectile generated
                ||!generated.TryCapturePresentationGeometry(beam?"beam":"whip",out var points))return false;
            tip=points[^1];return true;
        }
        tip=ForwardTip(projectile,data,entityId);return float.IsFinite(tip.X)&&float.IsFinite(tip.Y);
    }
    internal static void CaptureExplicitTrails(Projectile projectile,GeneratedItemData data,string entityId,
        VfxManifestSpec manifest,InfiniVfxState state)
    {
        ulong now=Main.GameUpdateCount;
        if(Main.dedServ||manifest is null||!manifest.HasSlots||state.LastTrailUpdate==now)return;
        state.LastTrailUpdate=now;
        foreach(var slot in manifest.Slots) {
            if(slot.EntityId!=entityId||slot.Trail is not {} trail)continue;
            if(!state.TrailHistory.TryGetValue(slot.Id,out var history))state.TrailHistory[slot.Id]=history=new();
            for(int i=history.Count-1;i>=0;i--)
                if(now<history[i].Tick||now-history[i].Tick>=32)history.RemoveAt(i);
            Vector2 position=projectile.Center;
            if(trail.Source=="tip"&&!TryExplicitTrailTip(projectile,data,entityId,out position))continue;
            VfxTrailPose? pose=null;
            // Both sprite modes queue a cold texture. Only sampled copies freeze a pose.
            if(trail.Draw=="sprites"&&TrailTexture(data,entityId,trail,out var selected) is {} texture&&trail.Pose=="sampled")
                pose=CaptureTrailPose(texture,projectile,data.RuntimeProgram.TryGetEntity(entityId),selected,trail);
            if(history.Count==32)history.RemoveAt(history.Count-1);
            history.Insert(0,new(now,position,pose));
        }
    }
    private static void DrawExplicitTrail(Texture2D pixel,Projectile projectile,GeneratedItemData data,string entityId,VfxSlotSpec slot,VfxManifestSpec manifest,ref InfiniVfxState state)
    {
        if(!projectile.active||!state.TrailHistory.TryGetValue(slot.Id,out var history))return;
        var trail=slot.Trail!;
        Texture2D? texture=null;VfxTrailPose? pose=null;
        if(trail.Draw=="sprites") {
            texture=TrailTexture(data,entityId,trail,out var selected);if(texture is null)return;
            if(trail.Pose=="current")pose=CaptureTrailPose(texture,projectile,data.RuntimeProgram.TryGetEntity(entityId),selected,trail);
        }
        var budgetState=state;
        DrawExplicitTrailSamples(pixel,texture,history,trail,slot.Blend!,Main.GameUpdateCount,pose,()=>SpendDraw(manifest,ref budgetState,1));
    }
    internal static void DrawExplicitTrailSamples(Texture2D pixel,Texture2D? texture,IReadOnlyList<VfxTrailSample> history,VfxHistoryTrailSpec trail,string blend,ulong now,VfxTrailPose? currentPose,Func<bool> spend)
    {
        var opacity=VfxNumberRamp.Copy(trail.OpacityProfile);
        VfxTrailSample? previous=null;
        foreach(var sample in history) {
            if(now<sample.Tick)continue;
            ulong age=now-sample.Tick;
            if(age>=(ulong)trail.HistoryTicks||age<(ulong)trail.FirstSampleAgeTicks||(age-(ulong)trail.FirstSampleAgeTicks)%(ulong)trail.SampleStepTicks!=0)continue;
            float alpha=opacity.At(age/(float)trail.HistoryTicks);
            Color color=ApplyBlend(trail.Color.ToColor()*alpha,blend);
            if(trail.Draw=="stroke") {
                if(previous is {} p&&p.Tick>=sample.Tick&&p.Tick-sample.Tick==(ulong)trail.SampleStepTicks&&alpha>0&&trail.WidthPx!.Value>0&&Vector2.DistanceSquared(p.Position,sample.Position)>0) {
                    if(!spend())break;
                    DrawLine(pixel,p.Position-Main.screenPosition,sample.Position-Main.screenPosition,color,trail.WidthPx.Value,preserveWidth:true);
                }
                previous=sample;
            } else {
                var pose=trail.Pose=="sampled"?sample.Pose:currentPose;
                if(texture is null||pose is not {} draw||alpha<=0||trail.Scale<=0)continue;
                if(!spend())break;
                VfxTextureUv.Copy(trail.Texture!.Uv).Draw(Main.spriteBatch,texture,sample.Position-Main.screenPosition+new Vector2(0,draw.GfxOffY),color,
                    draw.Rotation,draw.Origin,draw.Scale,draw.Effects);
            }
        }
    }
}
