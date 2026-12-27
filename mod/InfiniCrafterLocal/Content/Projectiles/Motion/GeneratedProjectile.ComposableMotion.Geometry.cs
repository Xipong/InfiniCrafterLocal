#nullable enable
using System;
using InfiniCrafterLocal.Common.Models;
using InfiniCrafterLocal.Common.VFX;
using Microsoft.Xna.Framework;
using Microsoft.Xna.Framework.Graphics;
using Terraria;

namespace InfiniCrafterLocal.Content.Projectiles;

public sealed partial class GeneratedProjectile
{
    private GeneratedProjectile? FindMotionPoseWriter(Player owner)
    {
        GeneratedProjectile? selected = null;
        void Consider(GeneratedProjectile candidate) {
            if (!candidate._configured || !candidate.Projectile.active || candidate.Projectile.owner != owner.whoAmI
                || candidate._generatedItemId != _generatedItemId || candidate._entity?.ArmPose is not { } pose
                || !candidate.IsPrimaryRuntimeEntity || candidate._activationDelayTicks > 0
                || !candidate.MotionWindowActive(pose.Window)) return;
            if (selected is null || candidate.Projectile.identity < selected.Projectile.identity
                || candidate.Projectile.identity == selected.Projectile.identity && candidate.Projectile.whoAmI < selected.Projectile.whoAmI)
                selected = candidate;
        }
        Consider(this);
        foreach (var body in Main.projectile)
            if (body?.ModProjectile is GeneratedProjectile candidate) Consider(candidate);
        return selected;
    }

    private void BuildLashPoints(Vector2 anchor, Vector2 axis, float progress, float reachPx, int segments,
        float sweepStart, float sweepEnd, float bendRatio, float gravity, int facing, float rangeMultiplier)
    {
        _whipPoints.Clear();
        float extension = MathF.Sin(progress * MathHelper.Pi);
        Vector2 direction = axis.RotatedBy(MathHelper.Lerp(sweepStart, sweepEnd, progress) * facing * gravity);
        Vector2 normal = direction.RotatedBy(MathHelper.PiOver2);
        float reach = reachPx * rangeMultiplier * extension;
        for (int i = 0; i <= segments; i++) {
            float t = i / (float)segments;
            float bend = MathF.Sin(t * MathHelper.Pi) * MathF.Sin(progress * MathHelper.TwoPi) * reach * bendRatio * gravity;
            _whipPoints.Add(anchor + direction * reach * t + normal * bend);
        }
    }
    private void CalculateMotionFrontHand(Player owner, Vector2 axis, int durationTicks, string startStretch,
        string peakStretch, string endStretch, double peakProgress,
        out Player.CompositeArmStretchAmount stretch, out float localArmRotation, out Vector2 hand)
    {
        double ticks = _age / (double)Math.Max(1, Projectile.extraUpdates + 1);
        double t = Math.Clamp(ticks / durationTicks, 0d, 1d);
        int start = RuntimeArmPoseSpec.FrontHandStretchRank(startStretch);
        int peak = RuntimeArmPoseSpec.FrontHandStretchRank(peakStretch);
        int end = RuntimeArmPoseSpec.FrontHandStretchRank(endStretch);
        double rankValue = MotionCurve(t, start, peak, end, peakProgress);
        double length = 4d + 2d * rankValue;
        int nearest = 0; double distance = double.PositiveInfinity;
        for (int rank = 0; rank <= 3; rank++) {
            double candidate = Math.Abs(4d + 2d * rank - length);
            if (candidate < distance) { nearest = rank; distance = candidate; }
        } // ties choose shorter native length, independent of extension direction
        stretch = nearest switch {
            0 => Player.CompositeArmStretchAmount.None,
            1 => Player.CompositeArmStretchAmount.Quarter,
            2 => Player.CompositeArmStretchAmount.ThreeQuarters,
            3 => Player.CompositeArmStretchAmount.Full,
            _ => throw new InvalidOperationException("invalid admitted native front-arm stretch"),
        };
        localArmRotation = axis.ToRotation() - owner.fullRotation - MathHelper.PiOver2;
        hand = owner.RotatedRelativePoint(owner.GetFrontHandPosition(stretch, localArmRotation), addGfxOffY: false);
    }

    // Shared adapter for external sprite/VFX owners. No draw-time mutation or
    // texture-dependent physics.
    internal bool TryGetMotionPresentationAxis(out Vector2 axis)
    {
        axis = _initialDirection;
        if (!_configured || _entity?.Aim is null) return false;
        axis = MotionAxis(Owner(), publish: false); return true;
    }
    // Workbench observes the same attachment and offset used by the body and its stamps.
    // A tile hit may latch a return after AI, before the first actual return update.
    private RuntimeAttachmentSpec? PresentationHandAttachment =>
        _entity?.Attachment is { Anchor: "front_hand" } attachment
        && MotionWindowActive(attachment.Window, _age, _released, _returning && _returnAge <= _age, _releaseAge, _returnAge)
            ? attachment : null;

    internal bool HasFrontHandAttachment => PresentationHandAttachment is not null;
    internal Vector2 FrontHandAttachmentOffset => PresentationHandAttachment is { } attachment
        ? HandOffset(attachment) : Vector2.Zero;

    private Vector2 HandOffset(RuntimeAttachmentSpec attachment)
    {
        Vector2 axis = MotionAxis(Owner(), publish: false);
        return axis * attachment.AxisOffsetPx + axis.RotatedBy(MathHelper.PiOver2) * attachment.NormalOffsetPx;
    }

    internal Vector2 MotionSpriteOrigin(SpritePresentationSelection selected,
        int width, int height, float scale, SpriteEffects effects, float drawRotation)
    {
        if (selected.TextureLocalPose || PresentationHandAttachment is not { } attachment)
            return new Vector2(width * .5f, height * .5f);
        var grip = selected.Grip ?? throw new InvalidOperationException("front-hand body requires selected authored grip");
        grip.Validate();
        Vector2 local = HandOffset(attachment).RotatedBy(-drawRotation);
        if ((effects & SpriteEffects.FlipHorizontally) != 0) local.X = -local.X;
        if ((effects & SpriteEffects.FlipVertically) != 0) local.Y = -local.Y;
        // Reuse the immutable sprite-anchor kernel even for a normal offset and
        // independently rotated body. This exact anchor can be frozen by VFX.
        // Reach is real rigid-body translation and is never canceled here.
        var anchor = new InfiniVfxSpriteAnchor((float)grip.NormalizedX, (float)grip.NormalizedY,
            local.ToRotation() * (180f / MathHelper.Pi), local.Length());
        return anchor.Origin(width, height, scale, effects);
    }
}
