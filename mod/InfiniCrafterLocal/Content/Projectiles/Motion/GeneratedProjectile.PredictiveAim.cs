#nullable enable
using System;
using Microsoft.Xna.Framework;
using Terraria;

namespace InfiniCrafterLocal.Content.Projectiles;

public sealed partial class GeneratedProjectile
{
    // Selection, range and line of sight always use the current NPC. Only the
    // steering point extrapolates its velocity, measured in pixels per world tick.
    private Vector2 NpcAimPoint(NPC target, float speedPerUpdate, int extraUpdates, int? maxLeadTicks)
    {
        Vector2 center = target.Center;
        if (maxLeadTicks is not int limit || target.velocity == Vector2.Zero)
            return center;

        Vector2 origin = Projectile.Center;
        double dx = (double)center.X - origin.X, dy = (double)center.Y - origin.Y;
        double vx = target.velocity.X, vy = target.velocity.Y;
        double speed = speedPerUpdate * (1d + extraUpdates);
        double distanceSquared = dx * dx + dy * dy;
        if (distanceSquared == 0d || !(speed > 0d) || !double.IsFinite(speed)
            || !double.IsFinite(vx) || !double.IsFinite(vy))
            return center;

        // Solve |d + v*t| = speed*t for the earliest positive t. Use the
        // rationalized root on approach to avoid cancellation and to include
        // the linear (equal-speed) case without dividing by zero.
        double dot = dx * vx + dy * vy;
        double cross = dx * vy - dy * vx;
        double discriminant = distanceSquared * speed * speed - cross * cross;
        double advantage = speed * speed - (vx * vx + vy * vy);
        if (discriminant < 0d || (dot >= 0d && advantage <= 0d))
            return center;

        double root = Math.Sqrt(discriminant);
        double time = dot < 0d ? distanceSquared / (root - dot) : (root + dot) / advantage;
        if (!(time > 0d) || !double.IsFinite(time)) return center;
        time = Math.Min(time, limit);
        Vector2 predicted = new((float)(center.X + vx * time), (float)(center.Y + vy * time));
        // A very close intercept can round back onto the shooter in float world coordinates.
        float separation = Vector2.DistanceSquared(origin, predicted);
        return separation > 0f && float.IsFinite(separation) ? predicted : center;
    }
}
