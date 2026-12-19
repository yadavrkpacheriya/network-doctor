package com.pacheriya.nd_agent

import android.app.Activity
import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.view.Gravity
import android.view.ViewGroup
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView

/**
 * The full-screen "this app is blocked" page a child sees when a screen-time limit, bedtime, the blocklist or
 * the adult-app filter stops an app. It only shows a message and a Home button - it cannot be used to get
 * around the block. The decision itself is made in Dart (parental.dart, fully tested); this screen just
 * reports the reason the Dart side passed in.
 */
class BlockActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val reason = intent.getStringExtra("reason") ?: "This app is blocked right now."
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setBackgroundColor(Color.parseColor("#0F172A"))
            setPadding(60, 60, 60, 60)
        }
        root.addView(TextView(this).apply {
            text = "Network Doctor"
            setTextColor(Color.parseColor("#93C5FD"))
            textSize = 16f
            gravity = Gravity.CENTER
        })
        root.addView(TextView(this).apply {
            text = reason
            setTextColor(Color.WHITE)
            textSize = 22f
            gravity = Gravity.CENTER
            setPadding(0, 40, 0, 40)
        })
        root.addView(Button(this).apply {
            text = "OK"
            setOnClickListener { goHome() }
        })
        setContentView(root, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
    }

    override fun onBackPressed() { goHome() }

    private fun goHome() {
        startActivity(Intent(Intent.ACTION_MAIN).apply {
            addCategory(Intent.CATEGORY_HOME)
            flags = Intent.FLAG_ACTIVITY_NEW_TASK
        })
        finish()
    }
}
