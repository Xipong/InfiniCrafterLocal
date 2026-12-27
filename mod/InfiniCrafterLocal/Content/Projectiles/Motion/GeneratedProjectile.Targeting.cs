#nullable enable
using System;
using InfiniCrafterLocal.Common.Models;
using Microsoft.Xna.Framework;
using Terraria;

namespace InfiniCrafterLocal.Content.Projectiles;

public sealed partial class GeneratedProjectile
{
    private bool ShotHasIndependentDirection(RuntimeTargetingSpec? firing)
    {
        if (firing is null || _data is null) return false;
        var spawn = _data.RuntimeProgram.TryGetEntity(firing.ShotEntityId)?.Spawn;
        return spawn is not null && (spawn.Aim != "velocity"
            || spawn.OffsetPx == 0 && spawn.VelocityDistribution?.Kind is "radial" or "disk");
    }

    private NPC? SelectProjectileTarget(float rangePx, bool lineOfSight, string? policy,
        RuntimeTargetingSpec? firing = null, bool allowCoincident = false)
    {
        Vector2 center = Projectile.Center;
        float rangeSquared = rangePx * rangePx;
        float retainedScale = 1f - Math.Clamp(firing?.SameTargetBias ?? 0f, 0f, .9f);
        NPC? best = null;
        int bestPriority = int.MinValue;
        float bestScore = float.PositiveInfinity;

        void Consider(NPC? npc)
        {
            if (npc is null || !npc.active) return;
            float squared = Vector2.DistanceSquared(center, npc.Center);
            // A trigger can use a coincident NPC only when it needs no aim vector.
            if (!float.IsFinite(squared)) return;
            if (squared == 0f && !allowCoincident && !ShotHasIndependentDirection(firing)) return;
            float score = squared;
            if (firing is null)
            {
                if (squared > rangeSquared) return;
            }
            else
            {
                // Hard radius admits by geometry. Legacy soft range admits by discounted score.
                float distance = MathF.Sqrt(squared);
                if (firing.HardRange == true && distance > rangePx) return;
                score = npc.whoAmI == _lastTarget ? distance * retainedScale : distance;
                if (firing.HardRange != true && score >= rangePx) return;
            }

            int priority = policy switch
            {
                "boss_first" => npc.boss ? 1 : 0,
                "lowest_life" => -npc.life,
                "highest_life" => npc.life,
                _ => 0
            };
            // Ascending slots break exact ties. Only candidates that can improve need a sight test.
            if (priority < bestPriority || priority == bestPriority && score >= bestScore) return;
            if (!npc.CanBeChasedBy(Projectile)) return;
            if (lineOfSight && !(firing is null
                ? Collision.CanHitLine(Projectile.position, Projectile.width, Projectile.height, npc.position, npc.width, npc.height)
                : Collision.CanHit(Projectile.position, Projectile.width, Projectile.height, npc.position, npc.width, npc.height)))
                return;
            best = npc;
            bestPriority = priority;
            bestScore = score;
        }

        NPC? assigned = null;
        if (policy is "player_assigned_first" or "player_assigned_only")
        {
            if ((uint)Projectile.owner < Main.maxPlayers && Main.player[Projectile.owner] is { active: true } owner
                && (uint)owner.MinionAttackTargetNPC < Main.maxNPCs)
            {
                assigned = Projectile.OwnerMinionAttackTargetNPC;
                Consider(assigned);
            }
            if (best is not null || policy == "player_assigned_only") return best;
        }
        for (int i = 0; i < Main.maxNPCs; i++)
        {
            NPC? candidate = Main.npc[i];
            if (!ReferenceEquals(candidate, assigned)) Consider(candidate);
        }
        return best;
    }
}
