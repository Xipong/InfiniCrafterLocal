using System;
using System.Linq;
using System.Text.Json.Nodes;
using InfiniCrafterLocal.Common.Models;
using InfiniCrafterLocal.Common.Runtime;
using InfiniCrafterLocal.Content.Projectiles;
using Microsoft.Xna.Framework;
using Terraria;

internal static partial class EngineRuntimeChecks
{
    private static GeneratedItemData PredictiveMotionFixture(bool homing, int updates, int? limit)
    {
        var data = SwarmGameplayFixture();
        var root = data.RuntimeProgram.TryGetEntity("root")!;
        root.Collision.ExtraUpdates = updates - 1;
        root.Spawn.SpeedPxPerTick = 3f; // Deliberately different from both steering speeds.
        if (homing)
        {
            root.HomingModifier = new RuntimeHomingModifierSpec {
                RangeTiles = 5, RequireLineOfSight = false, MaxTurnRadiansPerUpdate = 1.5f,
                StartDelayTicks = 0, DurationTicks = 60,
            };
            if (limit.HasValue) root.HomingModifier.MaxLeadTicks = limit.Value;
        }
        else
        {
            var seek = new RuntimeSeekSpec {
                Target = "nearest_npc", SearchRangeTiles = 5, RequireLineOfSight = false,
                MaxSpeed = 10f / updates, VelocityLerpPerUpdate = 1f, LimitSpeedToDistance = false,
            };
            if (limit.HasValue) seek.MaxLeadTicks = limit.Value;
            root.Seek = new[] { seek };
        }
        return SwarmWire(data);
    }

    private static NPC PredictiveTarget(Projectile source)
    {
        // Exactly on the inclusive acquisition radius. Its intercept is outside.
        source.Center = new Vector2(1600, 1600);
        return Terraria.Main.npc[0] = new NPC {
            whoAmI = 0, active = true, life = 100, lifeMax = 100, damage = 1, width = 20, height = 20,
            Center = source.Center + new Vector2(80, 0), velocity = new Vector2(0, 6),
        };
    }

    private static void PredictiveAimSteersSeekAndHoming()
    {
        foreach (var role in SwarmRoles)
        foreach (bool homing in new[] { false, true })
        foreach (int updates in new[] { 1, 3, 6 })
        {
            using var scope = new SwarmRuntimeScope(role.Mode, role.Local);
            var data = PredictiveMotionFixture(homing, updates, 180);
            var entity = data.RuntimeProgram.TryGetEntity("root")!;
            var host = SwarmHost(data, entity);
            var body = host.Projectile;
            host.AI(); // Clear one-time spawn before observing steering synchronization.
            var npc = PredictiveTarget(body);
            bool authority = role.Name is "SP" or "owner-client";
            foreach (float lateral in new[] { 6f, -6f })
            {
                npc.velocity.Y = lateral;
                Vector2 before = Vector2.UnitX * ((homing ? 10f : 2f) / updates);
                body.velocity = before;
                body.netUpdate = false;
                host.AI();
                // 80 px forward + 60 px lateral in 10 world ticks, independent of substeps.
                AssertVfxNear(authority ? new Vector2(8, lateral) / updates : before, body.velocity,
                    role.Name + " seeks at desired speed or turns at current speed using the live target velocity");
                Equal(authority, body.netUpdate, "only the steering owner publishes the changed velocity");
            }
            if (!authority) continue;
            body.velocity = Vector2.UnitX * (10f / updates);
            if (homing) entity.HomingModifier!.MaxTurnRadiansPerUpdate = .1f;
            else entity.Seek![0].VelocityLerpPerUpdate = .25f;
            host.AI();
            AssertVfxNear(homing ? Vector2.UnitX.RotatedBy(-.1f) * (10f / updates)
                : new Vector2(9.5f, -1.5f) / updates, body.velocity,
                "prediction respects native turn limit and seek interpolation");
        }
    }

    private static void PredictiveAimHandlesInterceptionLimits()
    {
        using var scope = new SwarmRuntimeScope();
        var data = PredictiveMotionFixture(false, 1, 180);
        var host = SwarmHost(data, data.RuntimeProgram.TryGetEntity("root")!);
        var npc = PredictiveTarget(host.Projectile);
        foreach (var (vx, vy, expectedX, expectedY) in new[] {
            (-16f, 6f, 8f, 6f), // Two positive intersections. The second would point backwards.
            (-8f, 6f, 8f, 6f),  // Equal speeds, linear equation.
            (-8f, 10f, 0f, 10f), // Tangent.
            (6f, 6f, 8f, 6f),   // Receding but catchable.
            (8f, 6f, 10f, 0f), (12f, 6f, 10f, 0f), (0f, 11f, 10f, 0f),
            (0f, 0f, 10f, 0f), (float.NaN, 6f, 10f, 0f), (0f, float.PositiveInfinity, 10f, 0f),
        })
        {
            npc.velocity = new Vector2(vx, vy);
            host.Projectile.velocity = Vector2.UnitY;
            host.AI();
            AssertVfxNear(new Vector2(expectedX, expectedY), host.Projectile.velocity,
                "earliest positive intercept or finite direct aim for velocity " + npc.velocity);
        }
        npc.Center = host.Projectile.Center;
        npc.velocity = new Vector2(0, 6);
        host.AI();
        Equal(Vector2.Zero, host.Projectile.velocity, "coincident seek remains finite and does not invent a heading");

        foreach (bool homing in new[] { false, true })
        foreach (int? limit in new int?[] { null, 1, 5 })
        {
            var steering = PredictiveMotionFixture(homing, 2, limit);
            var actor = SwarmHost(steering, steering.RuntimeProgram.TryGetEntity("root")!);
            PredictiveTarget(actor.Projectile);
            actor.Projectile.velocity = Vector2.UnitX * 5f;
            actor.AI();
            Vector2 expected = Vector2.Normalize(new Vector2(80, 6 * (limit ?? 0))) * 5;
            AssertVfxNear(expected, actor.Projectile.velocity, "lead cap is in world ticks and omission retains direct aim");
        }
    }

    private static GeneratedItemData PredictiveShotFixture(int emitterUpdates, int shotUpdates, int? limit)
    {
        var data = MovingTargetFixture("move_straight", emitterUpdates - 1);
        var targeting = data.RuntimeProgram.TryGetEntity("root")!.Targeting;
        targeting.RangeTiles = 5;
        targeting.TargetPolicy = "boss_first";
        if (limit.HasValue) targeting.MaxLeadTicks = limit.Value;
        var shot = data.RuntimeProgram.TryGetEntity("shot")!;
        shot.LifetimeTicks = 60;
        shot.Damage = new RuntimeDamageSpec { Enabled = true, Damage = 23, Knockback = 2.5f };
        shot.Collision.ExtraUpdates = shotUpdates - 1;
        shot.Spawn.SpeedPxPerTick = 10f / shotUpdates;
        shot.Spawn.OffsetPx = 0;
        return SwarmWire(data);
    }

    private static void PredictiveAimUsesChildLaunchSpeed()
    {
        using var scope = new SwarmRuntimeScope();
        foreach (var (emitterUpdates, shotUpdates) in new[] { (1, 3), (3, 1), (2, 6) })
        foreach (int? limit in new int?[] { null, 5, 180 })
        {
            var data = PredictiveShotFixture(emitterUpdates, shotUpdates, limit);
            var root = data.RuntimeProgram.TryGetEntity("root")!;
            var shot = data.RuntimeProgram.TryGetEntity("shot")!;
            var host = SwarmHost(data, root);
            var npc = PredictiveTarget(host.Projectile);
            npc.boss = true;
            var nearer = Terraria.Main.npc[1] = new NPC {
                whoAmI = 1, active = true, life = 100, lifeMax = 100, damage = 1, width = 20, height = 20,
                Center = host.Projectile.Center - Vector2.UnitY * 24f
            };
            Equal(true, nearer.CanBeChasedBy(host.Projectile), "boss competes with a valid closer NPC");
            host.Projectile.velocity = new Vector2(3, -2);
            int interval = root.Targeting.IntervalTicks * emitterUpdates;
            using var entry = TargetEmissionEntry((source, position, velocity, damage, knockback) => {
                Equal(host.Projectile.Center, position, "prediction never shifts the native launch origin");
                Equal(23, damage, "target priority and lead preserve authored child damage");
                Equal(2.5f, knockback, "target priority and lead preserve authored child knockback");
                Equal(true, shot.LifetimeTicks > 10, "the shot can outlive the intercept");
                Equal(shotUpdates, shot.Collision.ExtraUpdates + 1, "wire retains child updates per world tick");
                Vector2 expected = Vector2.Normalize(new Vector2(80, 6 * Math.Min(limit ?? 0, 10))) * (10f / shotUpdates);
                AssertVfxNear(expected, velocity, "shot world speed determines intercept independently of emitter movement and cadence");
                // Project the observed native launch over ten unobstructed ticks at constant speed.
                Vector2 bossAtTen = npc.Center + npc.velocity * 10f;
                Vector2 shotAtTen = position + velocity * (10 * shotUpdates);
                if (limit == 180)
                    AssertVfxNear(bossAtTen, shotAtTen, "full lead meets the moving boss on tick ten");
                else
                    Equal(true, Vector2.Distance(bossAtTen, shotAtTen) > 20f, "direct or capped lead cannot silently use full prediction");
                if (!limit.HasValue)
                    AssertVfxNear(npc.Center, position + velocity * (8 * shotUpdates), "direct shot crosses the original boss center");
            });
            for (int i = 1; i < interval; i++) host.AI();
            Equal(true, ObserveTargetEmission(host.AI), "volley reaches native entry on the original firing tick");
            if (!limit.HasValue) continue;
            var budget = (RuntimeSpawnBudget)typeof(GeneratedProjectile).GetField("_activationSpawnBudget", RootPrivate)!.GetValue(host)!;
            int before = budget.Remaining;
            shot.Spawn.OverTarget.DelayTicks = 1;
            for (int i = 0; i < interval; i++) host.AI();
            Equal(before, budget.Remaining, "late incompatible child cannot fire or spend a reservation");
            Equal(new Vector2(0, 6), npc.velocity, "firing never changes the target's velocity");
        }
    }

    private static void PredictiveAimRejectsInvalidWire()
    {
        foreach (string key in new[] { "seek", "homingModifier", "targeting" })
        {
            var data = key == "targeting" ? PredictiveShotFixture(1, 3, 180) : PredictiveMotionFixture(key == "homingModifier", 1, 180);
            var document = JsonNode.Parse(data.ToNetworkJson())!;
            var component = LaunchRoot(document)[key]!;
            if (key == "seek") component = component[0]!;
            Equal(180, component["maxLeadTicks"]!.GetValue<int>(), "native roundtrip keeps " + key + " horizon");
            foreach (string invalid in new[] { "null", "-1", "0", "181", "0.5", "true" })
            {
                component["maxLeadTicks"] = JsonNode.Parse(invalid);
                Equal(true, GeneratedItemData.FromJson(document.ToJsonString()) is null, key + " refuses malformed horizon " + invalid);
            }
            if (key == "seek")
            {
                component["maxLeadTicks"] = 5;
                component["target"] = "owner_center";
                component.AsObject().Remove("searchRangeTiles");
                component.AsObject().Remove("requireLineOfSight");
                Equal(true, GeneratedItemData.FromJson(document.ToJsonString()) is null, "only NPC seek accepts lead");
                component.AsObject().Remove("maxLeadTicks");
                Equal(true, GeneratedItemData.FromJson(document.ToJsonString()) is not null, "direct owner seek remains valid");
            }
        }
        string valid = PredictiveShotFixture(1, 1, 5).ToNetworkJson();
        foreach (var edit in new Action<JsonObject>[] {
            spawn => spawn["aim"] = "facing", spawn => spawn["placement"] = "cursor",
            spawn => spawn["offsetPx"] = 1, spawn => spawn.Remove("offsetPx"),
            spawn => spawn["overTarget"]!["delayTicks"] = 1, spawn => spawn["overTarget"]!["heightTiles"] = 2,
            spawn => spawn["speedPxPerTick"] = 0,
            spawn => {
                spawn["speedPxPerTick"] = 0;
                spawn["velocityDistribution"] = JsonNode.Parse("""{"kind":"fan_speed","minSpeedPxPerUpdate":4,"maxSpeedPxPerUpdate":8}""");
            },
        })
        {
            var document = JsonNode.Parse(valid)!;
            var shot = document["runtimeProgram"]!["entities"]!.AsArray().Single(row => (string?)row!["id"] == "shot")!;
            edit(shot["spawn"]!.AsObject());
            Equal(true, GeneratedItemData.FromJson(document.ToJsonString()) is null, "lead refuses incompatible launch contracts");
            LaunchRoot(document)["targeting"]!.AsObject().Remove("maxLeadTicks");
            Equal(true, GeneratedItemData.FromJson(document.ToJsonString()) is not null, "ordinary controller still accepts independent launch choices");
        }
    }
}
